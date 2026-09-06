#!/usr/bin/env python3
"""
Waktu Sholat display untuk Raspberry Pi + LCD I2C (RPLCD) + buzzer.

Disesuaikan dari versi drivers.LCD()/RPi.GPIO ke kondisi Raspberry Pi
saat ini (Model B Rev 2, OS Trixie):

  - LCD fisik Anda sekarang pakai backpack I2C (PCF8574, address 0x27,
    di bus I2C1 yang sama dengan OLED putih), jadi drivers.LCD() (LCD
    parallel/GPIO) diganti RPLCD.i2c.CharLCD. Dibuat adapter LCDAdapter
    supaya seluruh logic di bawahnya (write_string(text, line), clear(),
    backlight()) TIDAK perlu diubah -- cuma driver-nya yang diganti.
  - RPi.GPIO diganti gpiozero dengan pin factory lgpio, karena RPi.GPIO
    sering gak kompatibel di OS Trixie.
  - Beeper dipindah dari GPIO7 ke GPIO17 sesuai permintaan. Catatan:
    GPIO7 sebenarnya BENTROK dengan tombol SW rotary encoder di project
    ini, jadi pemindahan ke GPIO17 ini juga menghindari konflik pin.
  - Semua logic waktu sholat, alarm, rotasi baris LCD, fetch API dengan
    retry/backoff -- TIDAK diubah, persis seperti yang sudah Anda susun.

PENTING: LCD ini juga dipakai oleh menu_oled_rotary.py (sebagai jam/
tanggal real-time di background thread). Jangan jalankan dua-duanya
bersamaan -- mereka bakal rebutan kontrol I2C address yang sama (0x27).
Pilih salah satu, atau nanti kita gabungkan jadi satu program.

Wiring buzzer:
  + -> GPIO17 (pin 11)
  - -> GND
"""

import logging
import os
import signal
import socket
import subprocess
import sys
import time
from datetime import date, datetime

import requests

os.environ["GPIOZERO_PIN_FACTORY"] = "lgpio"
from gpiozero import OutputDevice

from RPLCD.i2c import CharLCD

# ---------------------------------------------------------------------------
# Konfigurasi
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)

BEEPER_PIN = 17  # dipindah dari GPIO7 (bentrok dengan SW rotary encoder)

LCD_ADDRESS = 0x27  # sama seperti LCD_ADDRESS di menu_oled_rotary.py
LCD_PORT = 1        # bus I2C1 (hardware), numpang bareng OLED putih

PRAYER_TIME_URL = "https://api.aladhan.com/v1/timingsByCity"
PRAYER_TIME_PARAMS = {
    "city": "Jakarta",
    "country": "Indonesia",
    "methodSettings": "20.0,null,18.0",
    "tune": "0,3,0,3,2,4,0,2,0",
}

TIME_MAPPING = {
    "Shubuh": "Fajr",
    "Dzuhur": "Dhuhr",
    "Wustho": "Asr",
    "Maghrib": "Maghrib",
    "Isya": "Isha",
}

FETCH_TIMEOUT_SECONDS = 10
FETCH_MAX_RETRIES = 3
FETCH_RETRY_BACKOFF_SECONDS = 5

ALARM_DURATION_SECONDS = 60      # total durasi tampilan alarm di LCD
ALARM_BEEP_SECONDS = 15          # berapa lama dari durasi itu dipakai buat beep
ALARM_FAST_BLINK_SECONDS = 15    # durasi awal pakai blink cepat (spt versi asli)
BLINK_INTERVAL_SECONDS = 0.2     # interval blink cepat
GENTLE_BLINK_EVERY_N = 4         # setelah fast-blink, kedip pelan tiap N step
STEP_SLEEP_SECONDS = 0.8         # jeda tiap step alarm (spt sleep(0.8) di asli)

MAIN_LOOP_SLEEP_SECONDS = 0.5
ROTATE_EVERY_N_LOOPS = 3         # ganti tampilan baris kedua (waktu sholat) tiap N loop

# Baris pertama LCD bergantian antara jam/tanggal dan info sistem.
# Tiap entri: (nama_layar, berapa_lama_ditampilkan_dalam_detik)
LINE1_SCREENS = [
    ("CLOCK", 8),
    ("IP", 4),
    ("UPTIME", 4),
]

# ---------------------------------------------------------------------------
# Adapter LCD: bikin RPLCD punya API yang sama seperti drivers.LCD() lama
# ---------------------------------------------------------------------------


class LCDAdapter:
    """Wrapper RPLCD.i2c.CharLCD supaya API-nya sama seperti drivers.LCD():
    write_string(text, line), clear(), backlight(bool)."""

    def __init__(self, address=LCD_ADDRESS, port=LCD_PORT, cols=16, rows=2):
        self._lcd = CharLCD(
            i2c_expander="PCF8574",
            address=address,
            port=port,
            cols=cols,
            rows=rows,
            charmap="A02",
            auto_linebreaks=True,
            backlight_enabled=True,
        )
        self._cols = cols

    def write_string(self, text, line):
        self._lcd.cursor_pos = (line - 1, 0)
        self._lcd.write_string(text[: self._cols].ljust(self._cols))

    def clear(self):
        self._lcd.clear()

    def backlight(self, state):
        self._lcd.backlight_enabled = bool(state)


# ---------------------------------------------------------------------------
# Setup GPIO & display
# ---------------------------------------------------------------------------

beeper = OutputDevice(BEEPER_PIN, active_high=True, initial_value=False)

display = LCDAdapter()

running = True


def signal_handler(sig, frame):
    global running
    running = False
    logging.info("Received signal to stop")


signal.signal(signal.SIGINT, signal_handler)
signal.signal(signal.SIGTERM, signal_handler)


def center_text(text, width=16):
    """Helper buat center text, sama seperti versi original."""
    if len(text) >= width:
        return text[:width]
    spaces = (width - len(text)) // 2
    return (" " * spaces) + text


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------


def fetch_prayer_timings():
    """Ambil jadwal sholat hari ini. Retry dengan backoff kalau gagal."""
    display.write_string("Fetching", 1)
    display.write_string("Data....", 2)

    for attempt in range(1, FETCH_MAX_RETRIES + 1):
        try:
            resp = requests.get(
                PRAYER_TIME_URL,
                params=PRAYER_TIME_PARAMS,
                timeout=FETCH_TIMEOUT_SECONDS,
            )
            resp.raise_for_status()
            data = resp.json()
            if data.get("code") == 200:
                return data["data"]["timings"]
            logging.error("API returned non-200 code: %s", data.get("code"))
        except (requests.RequestException, ValueError, KeyError) as e:
            logging.error(
                "Fetch attempt %d/%d failed: %s", attempt, FETCH_MAX_RETRIES, e
            )

        if attempt < FETCH_MAX_RETRIES:
            time.sleep(FETCH_RETRY_BACKOFF_SECONDS)

    return None


# ---------------------------------------------------------------------------
# Info sistem: IP address & uptime
# ---------------------------------------------------------------------------


def get_ip_address():
    """
    Ambil IP address lokal Raspberry Pi (interface yang dipakai untuk
    koneksi keluar). Tidak benar-benar mengirim data, cuma memakai UDP
    socket untuk membaca IP mana yang OS akan pakai.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(1)
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "No Network"


def get_uptime_string():
    """Format uptime Raspberry Pi jadi string singkat, misal '2d 03:15'."""
    try:
        with open("/proc/uptime", "r") as f:
            total_seconds = float(f.readline().split()[0])
    except (OSError, ValueError, IndexError):
        try:
            output = subprocess.check_output(["uptime", "-p"], text=True)
            return output.strip().replace("up ", "")[:16]
        except Exception:
            return "Unknown"

    days = int(total_seconds // 86400)
    hours = int((total_seconds % 86400) // 3600)
    minutes = int((total_seconds % 3600) // 60)

    if days > 0:
        return f"{days}d {hours:02d}:{minutes:02d}"
    return f"{hours:02d}:{minutes:02d}"


# ---------------------------------------------------------------------------
# Beeper / alarm
# ---------------------------------------------------------------------------


def beep():
    beeper.on()
    time.sleep(0.1)
    beeper.off()
    time.sleep(0.1)
    beeper.on()
    time.sleep(0.1)
    beeper.off()


def display_prayer_time(prayer_name, prayer_time):
    """
    Tampilkan alarm waktu sholat dengan efek blink, sama seperti versi
    original kamu, tapi tetap mengecek 'running' supaya bisa langsung
    berhenti kalau ada sinyal stop di tengah alarm.
    """
    display.clear()
    display.backlight(True)
    time.sleep(0.1)

    steps = int(ALARM_DURATION_SECONDS / STEP_SLEEP_SECONDS)
    fast_blink_steps = int(ALARM_FAST_BLINK_SECONDS / STEP_SLEEP_SECONDS)
    beep_steps = int(ALARM_BEEP_SECONDS / STEP_SLEEP_SECONDS)

    for i in range(steps):
        if not running:
            break

        display.clear()
        time.sleep(0.02)

        display.write_string("<<Waktu Sholat>>", 1)
        time.sleep(0.02)

        display.write_string(f"-- {prayer_name} --".center(16), 2)
        time.sleep(0.1)

        if i < fast_blink_steps:
            display.backlight(False)
            time.sleep(BLINK_INTERVAL_SECONDS)
            display.backlight(True)
            time.sleep(BLINK_INTERVAL_SECONDS)
        else:
            if i % GENTLE_BLINK_EVERY_N == 0:
                display.backlight(False)
                time.sleep(0.1)
                display.backlight(True)

        if i < beep_steps:
            beep()

        time.sleep(STEP_SLEEP_SECONDS)

    display.backlight(True)


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------


def get_due_prayer(timings, now, already_alerted_today):
    """
    Cek semua waktu sholat; kembalikan (nama, jam) kalau ada yang jatuh
    tempo SEKARANG dan belum di-alert hari ini. None kalau tidak ada.
    """
    current_hm = now.strftime("%H:%M")
    for prayer_name, api_key in TIME_MAPPING.items():
        prayer_time = timings.get(api_key)
        if prayer_time == current_hm and prayer_name not in already_alerted_today:
            return prayer_name, prayer_time
    return None


def build_screen_sequence():
    """Layar yang dirotasi di baris kedua: nama-nama waktu sholat saja."""
    return list(TIME_MAPPING.keys())


def get_screen_line(screen_name, timings):
    """Teks baris kedua untuk satu waktu sholat dalam rotasi."""
    prayer_time = timings.get(TIME_MAPPING[screen_name], "--:--")
    return center_text(f"{screen_name} >> {prayer_time}")


def get_line1_screen_name(elapsed_seconds):
    """
    Tentukan layar baris pertama (CLOCK / IP / UPTIME) berdasarkan
    posisi waktu dalam siklus LINE1_SCREENS.
    """
    cycle_length = sum(duration for _, duration in LINE1_SCREENS)
    position = elapsed_seconds % cycle_length
    running_total = 0
    for name, duration in LINE1_SCREENS:
        running_total += duration
        if position < running_total:
            return name
    return LINE1_SCREENS[0][0]


def get_line1_text(screen_name, now, show_seconds_separator):
    """Teks baris pertama: jam/tanggal, atau info sistem."""
    if screen_name == "CLOCK":
        return now.strftime(
            "%a %d-%b %H:%M" if show_seconds_separator else "%a %d-%b %H %M"
        )
    if screen_name == "IP":
        return center_text(f"IP: {get_ip_address()}")
    if screen_name == "UPTIME":
        return center_text(f"Uptime: {get_uptime_string()}")
    return " " * 16


def main():
    global running

    date_today = date.today()
    timings = fetch_prayer_timings()

    if not timings:
        display.write_string("Error fetching", 1)
        display.write_string("data", 2)
        logging.error("Could not fetch prayer timings on startup, exiting.")
        return

    already_alerted_today = set()
    screens = build_screen_sequence()
    screen_index = 0
    loop_counter = 0
    show_seconds_separator = True
    start_time = time.monotonic()

    while running:
        now = datetime.now()

        # Ganti hari -> refresh jadwal & reset status alert
        if date_today < date.today():
            new_timings = fetch_prayer_timings()
            if new_timings:
                timings = new_timings
                date_today = date.today()
                already_alerted_today = set()
                logging.info("Updated prayer timings for new day")
            else:
                logging.error("Failed to refresh timings for new day, keeping old data")

        # Cek apakah ada waktu sholat yang jatuh tempo sekarang
        due = get_due_prayer(timings, now, already_alerted_today)
        if due:
            prayer_name, prayer_time = due
            logging.info("Alarm: %s (%s)", prayer_name, prayer_time)
            already_alerted_today.add(prayer_name)
            display_prayer_time(prayer_name, prayer_time)
            continue  # langsung cek ulang state setelah alarm selesai

        # Baris pertama: rotasi jam/tanggal <-> IP <-> uptime
        elapsed_seconds = int(time.monotonic() - start_time)
        line1_screen = get_line1_screen_name(elapsed_seconds)
        if line1_screen == "CLOCK":
            show_seconds_separator = not show_seconds_separator
        line1 = get_line1_text(line1_screen, now, show_seconds_separator)
        display.write_string(line1.ljust(16), 1)

        # Baris kedua: rotasi waktu sholat berikutnya
        line2 = get_screen_line(screens[screen_index], timings)
        display.write_string(line2.ljust(16), 2)

        loop_counter += 1
        if loop_counter >= ROTATE_EVERY_N_LOOPS:
            loop_counter = 0
            screen_index = (screen_index + 1) % len(screens)

        time.sleep(MAIN_LOOP_SLEEP_SECONDS)

    display.clear()
    display.write_string("Halted...", 1)
    display.write_string("Halted...", 2)
    logging.info("Program halted")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        logging.exception(f"An error occurred: {e}")
    finally:
        display.clear()
        display.write_string("Halted...", 1)
        display.write_string("Halted...", 2)
        beeper.off()
        logging.info("Program ended")

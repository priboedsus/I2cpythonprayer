#!/usr/bin/env python

import drivers
import pyjq
import signal
from time import sleep
from datetime import datetime, date
import logging
import urllib.request
import RPi.GPIO as GPIO
import time
import signal
import sys

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

# Global variables
display = drivers.LCD()  # Menggunakan kelas LCD dari drivers.py
iteration = True
semicolon = True
beeperPin = 7

GPIO.setmode(GPIO.BCM)
GPIO.setwarnings(False)
GPIO.setup(beeperPin, GPIO.OUT, initial=GPIO.LOW)

PRAYER_TIME_URL = "https://api.aladhan.com/v1/timingsByCity?city=Jakarta&country=Indonesia&methodSettings=20.0,null,18.0&tune=0,3,0,3,2,4,0,2,0"
TIME_MAPPING = {"Shubuh": ".Fajr", "Dzuhur": ".Dhuhr", "Wustho": ".Asr", "Maghrib": ".Maghrib", "Isya": ".Isha"}

def signal_handler(sig, frame):
    global iteration
    iteration = False
    logging.info("Received signal to stop")

signal.signal(signal.SIGINT, signal_handler)
signal.signal(signal.SIGTERM, signal_handler)

def fetch_prayer_timings():
    try:
        display.write_string("Fetching", 1)
        display.write_string("Data....", 2)
        return pyjq.one(".data.timings", url=PRAYER_TIME_URL)
    except Exception as e:
        logging.error(f"Error fetching prayer timings: {e}")
        return None

def display_prayer_time(prayer_name, prayer_time):
    """Display prayer time with stable text and blinking effect"""
    display.clear()
    display.backlight(True)  # Ensure backlight is ON
    time.sleep(0.1)
    
    for i in range(200):
        # Write text with backlight ON
        display.clear()
        time.sleep(0.02)
        
        display.write_string("<<Waktu Sholat>>", 1)
        time.sleep(0.02)
        
        display.write_string(f"-- {prayer_name} --".center(16), 2)
        time.sleep(0.1)  # Let text stabilize
        
        # Blinking effect (reduced for better stability)
        if i < 30:  # Only blink for first 30 iterations
            display.backlight(False)
            sleep(0.2)
            display.backlight(True)
            sleep(0.2)
        else:
            # Gentle blink for remaining time
            if i % 4 == 0:
                display.backlight(False)
                sleep(0.1)
                display.backlight(True)
        
        if i < 15:
            beep()
        sleep(0.8)
    
    # Ensure backlight stays ON at the end
    display.backlight(True)

def beep():
    GPIO.output(beeperPin, GPIO.HIGH)
    time.sleep(.1)
    GPIO.output(beeperPin, GPIO.LOW)
    time.sleep(.1)
    GPIO.output(beeperPin, GPIO.HIGH)
    time.sleep(.1)
    GPIO.output(beeperPin, GPIO.LOW)

def center_text(text, width=16):
    """Helper function to center text"""
    if len(text) >= width:
        return text[:width]
    spaces = (width - len(text)) // 2
    return (' ' * spaces) + text

def main():
    global semicolon
    date_today = date.today()
    prayer_timings_today = fetch_prayer_timings()
    display_counter = 0
    prayer_index = 0

    if not prayer_timings_today:
        display.write_string("Error fetching", 1)
        display.write_string("data", 2)
        return

    while iteration:
        # Check if day changed, fetch new prayer times
        if date_today < date.today():
            prayer_timings_today = fetch_prayer_timings()
            date_today = date.today()
            logging.info("Updated prayer timings for new day")

        current_time = datetime.now()

        # Get current prayer info
        prayer_name = list(TIME_MAPPING.keys())[prayer_index]
        prayer_key = list(TIME_MAPPING.values())[prayer_index]
        pray_time = pyjq.one(prayer_key, prayer_timings_today)

        # Check if it's prayer time
        if pray_time == current_time.strftime("%H:%M"):
            display_prayer_time(prayer_name, pray_time)
        else:
            # Display current time with blinking colon
            line1 = current_time.strftime("%a %d-%b %H:%M" if semicolon else "%a %d-%b %H %M")
            semicolon = not semicolon
            display.write_string(line1.ljust(16), 1)  # Pad with spaces to clear old text

            # Display next prayer time
            line2 = f"{prayer_name} >> {pray_time}"
            display.write_string(center_text(line2).ljust(16), 2)  # Pad with spaces

            # Rotate through prayer times every 3 iterations (1.5 seconds)
            if display_counter < 2:
                display_counter += 1
            else:
                display_counter = 0
                prayer_index = (prayer_index + 1) % len(TIME_MAPPING)
        
        sleep(0.5)

    # Cleanup when program stops
    display.clear()
    display.write_string("Halted...", 1)
    display.write_string("Halted...", 2)
    GPIO.cleanup()
    logging.info("Program halted")

def test_display():
    """Function to test LCD display"""
    print("Testing LCD Display...")
    
    # Test basic display
    display.clear()
    display.write_string("Testing LCD", 1)
    display.write_string("Display...", 2)
    sleep(2)
    
    # Test backlight control
    print("Testing backlight...")
    for i in range(3):
        display.backlight(0)
        sleep(0.5)
        display.backlight(1)
        sleep(0.5)
    
    # Test cursor positioning
    print("Testing cursor positioning...")
    display.clear()
    display.set_cursor(0, 0)
    display.write_data(ord('A'))
    display.set_cursor(15, 0)
    display.write_data(ord('B'))
    display.set_cursor(0, 1)
    display.write_data(ord('C'))
    display.set_cursor(15, 1)
    display.write_data(ord('D'))
    sleep(2)
    
    # Test custom character (heart symbol)
    heart = [
        0b00000,
        0b01010,
        0b11111,
        0b11111,
        0b11111,
        0b01110,
        0b00100,
        0b00000
    ]
    display.create_char(0, heart)
    display.clear()
    display.write_string("Custom char:", 1)
    display.set_cursor(0, 1)
    display.write_data(0)  # Display custom character
    sleep(2)
    
    display.clear()
    print("LCD test completed!")

# SIMPLE TEST untuk verify backlight fix
def simple_backlight_test():
    """Simple test to verify backlight works correctly"""
    import drivers
    from time import sleep
    
    display = drivers.LCD()
    
    # Set text first
    display.clear()
    display.write_string("Backlight Test", 1)
    display.write_string("Should work!", 2)
    
    print("Testing backlight - watch the display...")
    
    # Test rapid switching
    for i in range(10):
        display.backlight(False)
        sleep(0.3)
        display.backlight(True)
        sleep(0.3)
        print(f"Blink {i+1}/10")
    
    print("✅ Test completed!")

if __name__ == "__main__":
    try:
        # simple_backlight_test
        # exit()
        main()
    except Exception as e:
        logging.exception(f"An error occurred: {e}")
    finally:
        display.clear()
        display.write_string("Halted...", 1)
        display.write_string("Halted...", 2)
        GPIO.cleanup()
        logging.info("Program ended")

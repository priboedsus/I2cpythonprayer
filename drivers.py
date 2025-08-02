# lcd_driver.py
import smbus
import time

class LCD:
    # LCD Constants
    LCD_WIDTH = 16
    LCD_CHR = 1
    LCD_CMD = 0
    LCD_LINE_1 = 0x80
    LCD_LINE_2 = 0xC0
    LCD_BACKLIGHT = 0x08
    ENABLE = 0b00000100

    def __init__(self, addr=0x27, port=1):
        self.addr = addr
        self.bus = smbus.SMBus(port)
        self.init_lcd()

    def init_lcd(self):
        """Initialize LCD"""
        self.write_cmd(0x03)
        self.write_cmd(0x03)
        self.write_cmd(0x03)
        self.write_cmd(0x02)
        self.write_cmd(0x28)  # 4-bit mode, 2 lines, 5x7 font
        self.write_cmd(0x0C)  # Display on, cursor off
        self.write_cmd(0x06)  # Entry mode
        self.write_cmd(0x01)  # Clear display
        time.sleep(0.002)

    def write_cmd(self, cmd):
        """Write command to LCD"""
        self.write_four_bits(cmd & 0xF0)
        self.write_four_bits((cmd << 4) & 0xF0)

    def write_data(self, data):
        """Write data to LCD"""
        self.write_four_bits(self.LCD_CHR | (data & 0xF0))
        self.write_four_bits(self.LCD_CHR | ((data << 4) & 0xF0))

    def write_four_bits(self, bits):
        """Write 4 bits to LCD"""
        bits |= self.LCD_BACKLIGHT
        self.bus.write_byte(self.addr, bits)
        self.strobe(bits)

    def strobe(self, data):
        """Strobe enable pin"""
        self.bus.write_byte(self.addr, (data | self.ENABLE))
        time.sleep(0.0005)
        self.bus.write_byte(self.addr, (data & ~self.ENABLE))
        time.sleep(0.0001)

    def clear(self):
        """Clear LCD"""
        self.write_cmd(0x01)
        time.sleep(0.002)

    def write_string(self, message, line):
        """Write string to specified line"""
        if line == 1:
            self.write_cmd(self.LCD_LINE_1)
        elif line == 2:
            self.write_cmd(self.LCD_LINE_2)
        
        for char in message:
            self.write_data(ord(char))

    def write_string_pos(self, message, line, pos):
        """Write string at specific position"""
        if line == 1:
            self.write_cmd(self.LCD_LINE_1 + pos)
        elif line == 2:
            self.write_cmd(self.LCD_LINE_2 + pos)
        
        for char in message:
            self.write_data(ord(char))

    def backlight(self, state):
        """Control backlight - RECOMMENDED VERSION"""
        # Store previous state
        old_backlight = self.LCD_BACKLIGHT
        
        # Set new backlight state
        if state:
            self.LCD_BACKLIGHT = 0x08
        else:
            self.LCD_BACKLIGHT = 0x00
        
        # Only send command if state changed
        if old_backlight != self.LCD_BACKLIGHT:
            try:
                # Send backlight command
                self.bus.write_byte(self.addr, self.LCD_BACKLIGHT)
                time.sleep(0.001)
                
                # Send enable pulse for reliability
                self.bus.write_byte(self.addr, self.LCD_BACKLIGHT | self.ENABLE)
                time.sleep(0.0005)
                self.bus.write_byte(self.addr, self.LCD_BACKLIGHT & ~self.ENABLE)
                time.sleep(0.0001)
                
            except Exception as e:
                # Silent fail - don't crash the program
                pass

    def cursor_blink(self, state):
        """Control cursor blinking"""
        if state:
            self.write_cmd(0x0F)  # Display on, cursor on, blink on
        else:
            self.write_cmd(0x0C)  # Display on, cursor off

    def shift_display(self, direction):
        """Shift display left or right"""
        if direction == "left":
            self.write_cmd(0x18)
        elif direction == "right":
            self.write_cmd(0x1C)

    def home(self):
        """Return cursor to home position"""
        self.write_cmd(0x02)
        time.sleep(0.002)

    def set_cursor(self, col, row):
        """Set cursor position"""
        if row == 0:
            self.write_cmd(0x80 + col)
        elif row == 1:
            self.write_cmd(0xC0 + col)

    def create_char(self, location, pattern):
        """Create custom character"""
        location &= 0x7  # We only have 8 locations 0-7
        self.write_cmd(0x40 | (location << 3))
        for i in range(8):
            self.write_data(pattern[i])


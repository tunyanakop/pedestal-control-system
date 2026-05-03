import time
import serial
from PyQt5.QtCore import QThread, pyqtSignal

class PositionMonitorThread(QThread):
    position_update = pyqtSignal(str, float)  

    def __init__(self, serial_port, parent=None):
        super().__init__(parent)
        self.ser = serial_port  
        self.running = False
        self.buffer = bytearray() 

    def run(self):
        self.running = True
        while self.running and self.ser and self.ser.is_open:
            packet = self.read_tpdo1_packet()
            if packet:
                position_data = self.parse_tpdo1(packet)
                if position_data:
                    axis, position_deg = position_data
                    self.position_update.emit(axis, position_deg)
            time.sleep(0.01)  

    def stop(self):
        self.running = False

    def read_tpdo1_packet(self):
        """Чтение пакета из буфера. Ищет данные между флагами 0x7E."""
        if self.ser.in_waiting > 0:
            self.buffer.extend(self.ser.read(self.ser.in_waiting))

        while b'\x7E' in self.buffer:
            start_idx = self.buffer.find(b'\x7E')
            
            if start_idx > 0:
                self.buffer = self.buffer[start_idx:]
            
            end_idx = self.buffer.find(b'\x7E', 1)
            
            if end_idx != -1:
                packet = self.buffer[:end_idx + 1]
                self.buffer = self.buffer[end_idx:]
                EXPECTED_PACKET_LEN = 13
                if len(packet) == EXPECTED_PACKET_LEN:
                    return packet
                else:
                    self.buffer = self.buffer[1:]
            else:
                break
                
        return None

    def crc_ccitt(self, data):
        """Calculate CRC-CCITT with initial value 0x0000."""
        crc = 0x0000
        polynomial = 0x1021
        for byte in data:
            crc ^= (byte << 8)
            for _ in range(8):
                if crc & 0x8000:
                    crc = (crc << 1) ^ polynomial
                else:
                    crc <<= 1
                crc &= 0xFFFF
        return crc

    def unstuff_packet(self, packet):
        """Remove byte stuffing from the packet (excluding frame flags)."""
        unstuffed = bytearray()
        i = 1
        while i < len(packet) - 1:
            if packet[i] == 0x7D and i + 1 < len(packet) - 1:
                i += 1
                if packet[i] == 0x5E:
                    unstuffed.append(0x7E)
                elif packet[i] == 0x5D:
                    unstuffed.append(0x7D)
            else:
                unstuffed.append(packet[i])
            i += 1
        return unstuffed

    def parse_tpdo1(self, packet):
        """Parse TPDO-1 packet and extract position in degrees."""
        unstuffed = self.unstuff_packet(packet)
        if len(unstuffed) != 11:
            return None

        if unstuffed[0] != 0x30:
            return None

        node_id = unstuffed[1]
        axis = "Azimuth" if node_id == 0x27 else "Elevation" if node_id == 0x47 else "Unknown"

        data_to_crc = unstuffed[:9]
        calc_crc = self.crc_ccitt(data_to_crc)
        packet_crc = (unstuffed[9] << 8) | unstuffed[10] 
        if calc_crc != packet_crc:
            return None  

        position_raw = (unstuffed[4] << 8) | unstuffed[3]
        position_deg = (position_raw / 0xFFFF) * 360.0
        return axis, position_deg
import time
from datetime import datetime, timedelta
from binascii import unhexlify
import serial
import serial.tools.list_ports as pyports
import crcmod.predefined
from PyQt5 import QtCore
from PyQt5.QtCore import QTimer, QThread, pyqtSignal
from PyQt5.QtWidgets import QFileDialog, QMainWindow
from automode import parse_file
from position_monitor import PositionMonitorThread
import view


class OPUCommands:
    """Константы шестнадцатеричных команд для управления устройством."""
    SLEW_LEFT = "7e4025010000380e6c467e"
    SLEW_RIGHT = "7e4025010000c7f171497e"
    SLEW_UP = "7e4045010000380e335e7e"
    SLEW_DOWN = "7e4045010000c7f12e517e"
    
    STOP_AZIMUTH = "7e4025010000000001b47e"
    STOP_ELEVATION = "7e404501000000005eac7e"


class PedestalController:
    """Класс для инкапсуляции всей логики работы с последовательным портом и формирования команд."""
    def __init__(self):
        self.ser = None

    def connect(self, port, baudrate):
        self.ser = serial.Serial(port, baudrate, timeout=1)
        return self.ser

    def disconnect(self):
        if self.is_connected():
            self.ser.close()

    def is_connected(self):
        return self.ser is not None and self.ser.is_open

    def send_emergency_stop(self):
        if self.is_connected():
            self.ser.write(bytes.fromhex(OPUCommands.STOP_ELEVATION))
            self.ser.write(bytes.fromhex(OPUCommands.STOP_AZIMUTH))

    def send_slew(self, direction):
        if not self.is_connected():
            return
            
        commands = {
            "left": (OPUCommands.SLEW_LEFT, OPUCommands.STOP_ELEVATION),
            "right": (OPUCommands.SLEW_RIGHT, OPUCommands.STOP_ELEVATION),
            "up": (OPUCommands.SLEW_UP, OPUCommands.STOP_AZIMUTH),
            "down": (OPUCommands.SLEW_DOWN, OPUCommands.STOP_AZIMUTH)
        }
        slew_cmd, stop_cmd = commands.get(direction, ("", ""))
        if slew_cmd:
            self.ser.write(bytes.fromhex(slew_cmd))
            self.ser.write(bytes.fromhex(stop_cmd))

    def stop_slew(self, direction):
        if not self.is_connected():
            return
            
        stop_commands = {
            "left": OPUCommands.STOP_AZIMUTH,
            "right": OPUCommands.STOP_AZIMUTH,
            "up": OPUCommands.STOP_ELEVATION,
            "down": OPUCommands.STOP_ELEVATION
        }
        cmd = stop_commands.get(direction, "")
        if cmd:
            self.ser.write(bytes.fromhex(cmd))

    def send_position_command(self, azimuth, elevation):
        if not self.is_connected():
            return None, None, None

        cmd_az, cmd_el = self._generate_command_line(azimuth, elevation)
        full_cmd_az = f"7E{cmd_az}{self._calculate_crc(cmd_az)}7E"
        full_cmd_el = f"7E{cmd_el}{self._calculate_crc(cmd_el)}7E"

        self.ser.write(bytes.fromhex(full_cmd_az))
        self.ser.write(bytes.fromhex(full_cmd_el))
        response = self.ser.read(12)
        return full_cmd_az, full_cmd_el, response

    @staticmethod
    def _generate_command_line(azimuth, elevation):
        az_lsb, az_msb = PedestalController._scale_angle_to_hex(azimuth)
        el_lsb, el_msb = PedestalController._scale_angle_to_hex(elevation)
        return f"402502{az_lsb}{az_msb}0000", f"404502{el_lsb}{el_msb}0000"

    @staticmethod
    def _scale_angle_to_hex(angle):
        angle = angle % 360
        scaled_value = int(angle * 0xFFFF / 360)
        hex_value = f"{scaled_value:04x}"
        return hex_value[2:], hex_value[:2]

    @staticmethod
    def _calculate_crc(command):
        crc16 = crcmod.predefined.Crc('xmodem')
        crc16.update(unhexlify(command))
        return crc16.hexdigest()


class AutoModeThread(QThread):
    """Поток для выполнения автоматических команд из файла без блокировки интерфейса."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.parent = parent

    def run(self):
        self.parent.run_auto_mode()


class MainView(QMainWindow, view.Ui_MainWindow):
    """Главное окно приложения."""
    auto_mode_signal = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setupUi(self)
        
        self.controller = PedestalController()
        self.manual_send_timer = QTimer(self)
        self.position_thread = None
        self.auto_mode_stopped = False
        
        self.initialize_ui()
        self.load_settings()
        self.setup_connections()

    def setup_connections(self):
        self.AutoBtn.clicked.connect(self.start_auto_mode)
        self.saveBtn.clicked.connect(self.save_settings)
        self.emergencyBtn.clicked.connect(self.emergency_stop)
        self.stopAutoBtn.clicked.connect(self.stop_auto_mode_and_reset_ui)
        self.ManualBtn.clicked.connect(self.manual_mode)
        self.connectBtn.clicked.connect(self.connect_to_com)
        self.disconnectBtn.clicked.connect(self.disconnect_from_com)
        self.chooseFileBtn.clicked.connect(self.choose_file)
        
        for btn, direction in [(self.leftBtn, "left"), (self.rightBtn, "right"), 
                               (self.upBtn, "up"), (self.downBtn, "down")]:
            btn.pressed.connect(lambda d=direction: self.start_sending_command(d))
            btn.released.connect(lambda d=direction: self.stop_sending_command(d))
            
        self.auto_mode_signal.connect(self.log_message)

    def log_message(self, message):
        self.textEdit.append(message)

    def update_position(self, axis, position_deg):
        if axis == "Azimuth":
            self.curAZ.setText(f"{position_deg:.2f}°")
        elif axis == "Elevation":
            self.curHE.setText(f"{position_deg:.2f}°")

    def initialize_ui(self):
        self.portBox.clear()
        for port in pyports.comports():
            self.portBox.addItem(port.device)
        
        preset_angles = [(self.az0, 0), (self.he0, 0), (self.az90, 90), 
                         (self.he90, 90), (self.az180, 180), (self.he180, 180)]
        for button, angle in preset_angles:
            if "az" in button.objectName().lower():
                button.clicked.connect(lambda checked, a=angle: self.azSpinBox.setValue(a))
            else:
                button.clicked.connect(lambda checked, a=angle: self.heSpinBox.setValue(a))

    def connect_to_com(self):
        port = self.portBox.currentText()
        baudrate = int(self.baudrateBox.currentText())
        try:
            self.log_message("Попытка подключения...")
            raw_serial = self.controller.connect(port, baudrate)
            self.log_message("Соединение установлено")
            self.enable_controls(True)
            
            self.position_thread = PositionMonitorThread(raw_serial, self)
            self.position_thread.position_update.connect(self.update_position)
            self.position_thread.start()
        except serial.SerialException as e:
            self.log_message(f"Ошибка соединения: {e}")
            self.enable_controls(False)

    def disconnect_from_com(self):
        self.controller.disconnect()
        self.log_message("Соединение разорвано")
        if self.position_thread:
            self.position_thread.stop()
            self.position_thread.wait()
        self.enable_controls(False)

    def enable_controls(self, connected):
        self.groupBox.setEnabled(connected)
        self.groupBox_2.setEnabled(connected)
        self.emergencyBtn.setEnabled(connected)
        self.disconnectBtn.setEnabled(connected)
        self.connectBtn.setEnabled(not connected)

    def start_auto_mode(self):
        self.auto_mode_stopped = False
        if hasattr(self, 'selected_file'):
            self.auto_thread = AutoModeThread(self)
            self.pushButton.setText("ВКЛ")
            self.pushButton.setStyleSheet('background-color: #00d900; color: black;')
            self.groupBox.setEnabled(False)
            self.groupBox.setTitle("Ручная настройка (недоступно при автоматическом режиме)")
            self.auto_thread.start()
        else:
            self.log_message("Файл не выбран.")

    def stop_auto_mode_and_reset_ui(self):
        self.stop_auto_mode()
        self.pushButton.setText("ОТКЛ")
        self.pushButton.setStyleSheet('background-color: #ff0004; color: black;')
        self.groupBox.setEnabled(True)
        self.groupBox.setTitle("Ручная настройка")

    def stop_auto_mode(self):
        self.auto_mode_stopped = True

    def closeEvent(self, event):
        self.stop_auto_mode()
        if self.position_thread:
            self.position_thread.stop()
            self.position_thread.wait()
        self.controller.disconnect()
        event.accept()

    def run_auto_mode(self):
        data_list = parse_file(self.selected_file)
        if not data_list:
            self.auto_mode_signal.emit("Нет данных")
            return

        self.auto_mode_signal.emit("Автоматический режим включен")
        for azimuth, elevation, time_str in data_list:
            if self.auto_mode_stopped:
                break
            try:
                target_datetime = datetime.strptime(time_str, '%d %b %Y %H:%M:%S.%f')
            except ValueError as e:
                self.auto_mode_signal.emit(f"Ошибка парсинга времени: {time_str} - {e}")
                break

            current_datetime = datetime.now()
            self.auto_mode_signal.emit(f"Следующая команда: {target_datetime.strftime('%Y-%m-%d %H:%M:%S.%f')}")
            
            if target_datetime < current_datetime - timedelta(seconds=10):
                self.auto_mode_signal.emit(f"Пропуск команды. Время {target_datetime} устарело.")
                continue

            while current_datetime < target_datetime and not self.auto_mode_stopped:
                time.sleep(0.01)
                current_datetime = datetime.now()

            if self.auto_mode_stopped:
                break

            az, el = self.apply_corrections(int(azimuth), int(elevation))
            self.send_command_auto(az, el)
            self.auto_mode_signal.emit(f"{target_datetime.strftime('%H:%M:%S')}: отправлена команда для {az} и {el}")

        self.auto_mode_signal.emit("Автоматический режим отключен")

    def apply_corrections(self, azimuth, elevation):
        if self.checkBox.isChecked():
            azimuth += int(self.azCorr.value())
            elevation += int(self.heCorr.value())
        return azimuth, elevation

    def send_command_auto(self, azimuth, elevation):
        if not self.controller.is_connected():
            self.log_message("Ошибка: Устройство не подключено.")
            return

        cmd_az, cmd_el, response = self.controller.send_position_command(azimuth, elevation)
        self.log_message(f"Отправлена команда: {cmd_az}")
        if response:
            self.log_message(f"Response: {response.hex()}")

    def choose_file(self):
        file_path, _ = QFileDialog.getOpenFileName(self, "Choose a File")
        if file_path:
            self.selected_file = file_path
            self.label.setText(file_path)
        else:
            self.label.setText("Файл не выбран")

    def emergency_stop(self):
        self.stop_auto_mode_and_reset_ui()
        if self.controller.is_connected():
            self.controller.send_emergency_stop()
            self.log_message("Устройство аварийно остановлено")
        else:
            self.log_message("Ошибка: Устройство не подключено.")

    def start_sending_command(self, direction):
        if self.controller.is_connected() and not self.manual_send_timer.isActive():
            self.manual_send_timer.timeout.connect(lambda: self.controller.send_slew(direction))
            self.manual_send_timer.start(100)

    def stop_sending_command(self, direction):
        self.manual_send_timer.stop()
        self.controller.stop_slew(direction)

    def manual_mode(self):
        if not self.controller.is_connected():
            self.log_message("Подключитесь к устройству!")
            return

        az, el = self.apply_corrections(int(self.azSpinBox.text()), int(self.heSpinBox.text()))
        cmd_az, cmd_el, response = self.controller.send_position_command(az, el)

        self.log_message(f"Команда по азимуту: {cmd_az}")
        self.log_message(f"Команда по высоте: {cmd_el}")
        if response:
            self.log_message(response.hex())

    def load_settings(self):
        settings = QtCore.QSettings("None", "OPU")
        self.azCorr.setValue(settings.value("azimuth_correction", 0, type=int))
        self.heCorr.setValue(settings.value("elevation_correction", 0, type=int))

    def save_settings(self):
        settings = QtCore.QSettings("None", "OPU")
        settings.setValue("azimuth_correction", self.azCorr.value())
        settings.setValue("elevation_correction", self.heCorr.value())
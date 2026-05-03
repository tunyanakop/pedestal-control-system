import sys
from PyQt5 import QtWidgets
from mView import MainView

def main():
    app = QtWidgets.QApplication(sys.argv)
    window = MainView()
    window.show()
    app.exec_()

if __name__ == '__main__':
    main()
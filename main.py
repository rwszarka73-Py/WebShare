"""WebShare - startup (like Program.vb / Sub Main)."""
import sys

from PySide6.QtWidgets import QApplication

import pystudio_runtime
from form1 import Form1


def main():
    app = QApplication(sys.argv)
    pystudio_runtime.setup_app(app)   # name, version and icon from the .pyproj
    form = Form1()
    form.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

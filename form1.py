"""Form1 - your code for this form (like Form1.vb).

The layout lives in form1.ui. PyStudio regenerates ui_form1.py from it
automatically - don't edit ui_form1.py by hand (like Form1.Designer.vb).
"""
import os
import threading
import time

import pystudio_runtime
from pystudio_runtime import Form, msgbox
from PySide6.QtCore import QObject, QSettings, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QFileDialog, QLineEdit

import server
import theme
import tunnel
from ui_form1 import Ui_Form1

HELP_TEXT = (
    "People on the same Wi-Fi or network as you can use the first address right away.\n\n"
    "SECURE INTERNET LINK (checked - recommended)\n"
    "WebShare uses a free Cloudflare quick tunnel: no router access, no account, and it works even "
    "when your internet provider blocks incoming connections. You get an https://....trycloudflare.com "
    "link that changes each time you start sharing. The first time, WebShare downloads Cloudflare's "
    "small tunnel program (about 40 MB). Uploads through the link are limited to 100 MB per file.\n"
    "Anyone with the link can reach your files, so set a password.\n\n"
    "PLAIN INTERNET ADDRESS (unchecked) - needs router access:\n"
    "1. Open your router's settings page (often http://192.168.1.1 or http://192.168.0.1).\n"
    "2. Find Port Forwarding (sometimes under NAT, Gaming or Advanced).\n"
    "3. Forward TCP port {port} to this computer's address, {ip}.\n"
    "4. Send them the internet address shown in WebShare.\n\n"
    "Tips:\n"
    "- Set a password when sharing over the internet.\n"
    "- If Ubuntu's firewall is on, allow the port:  sudo ufw allow {port}/tcp\n"
    "- On Windows, click Allow access when the firewall asks.\n"
    "- Some internet providers (and most mobile hotspots) block incoming connections; "
    "then only the network address works.\n"
    "- Stop sharing when you're done."
)


class _Bridge(QObject):
    """Moves messages from the server's threads to the window safely."""
    log = Signal(str)
    public_ip = Signal(str)
    tunnel_url = Signal(str)
    tunnel_error = Signal(str)


class Form1(Form):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.ui = Ui_Form1()
        self.ui.setupUi(self)   # builds the controls (like InitializeComponent)
        pystudio_runtime.setup_form(self)   # Anchor, StartPosition, FormBorderStyle...

        self.setStyleSheet(theme.STYLE)
        self.server = None
        self.tunnel = None
        self.started_at = 0.0
        self.settings = QSettings("WebShare", "WebShare")
        self.bridge = _Bridge()
        self.bridge.log.connect(self._append_log)
        self.bridge.public_ip.connect(self._show_public_ip)
        self.bridge.tunnel_url.connect(self._show_tunnel_url)
        self.bridge.tunnel_error.connect(self._show_tunnel_error)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._update_status)

        # Remember last time's choices
        folder = self.settings.value("folder", "")
        if folder and os.path.isdir(folder):
            self.ui.folderTextBox.setText(folder)
        self.ui.portNumeric.setValue(int(self.settings.value("port", 8000)))
        self.ui.uploadsCheckBox.setChecked(self.settings.value("uploads", "false") == "true")
        self.ui.internetCheckBox.setChecked(self.settings.value("internetLink", "true") == "true")

        # Event wiring - double-click a control in the designer to add one here
        self.ui.browseButton.clicked.connect(self.browseButton_click)
        self.ui.startButton.clicked.connect(self.startButton_click)
        self.ui.copyLocalButton.clicked.connect(lambda: self._copy(self.ui.localUrlTextBox))
        self.ui.copyPublicButton.clicked.connect(lambda: self._copy(self.ui.publicUrlTextBox))
        self.ui.openLocalButton.clicked.connect(self.openLocalButton_click)
        self.ui.helpButton.clicked.connect(self.helpButton_click)
        self.ui.clearLogButton.clicked.connect(self.ui.logTextArea.clear)
        self.ui.showPasswordCheckBox.toggled.connect(self.showPasswordCheckBox_toggled)

        self._set_running(False)

    # ------------------------------------------------------------ events
    def browseButton_click(self):
        start = self.ui.folderTextBox.text() or os.path.expanduser("~")
        folder = QFileDialog.getExistingDirectory(self, "Choose a folder to share", start)
        if folder:
            self.ui.folderTextBox.setText(folder)

    def startButton_click(self):
        if self.server:
            self._stop()
        else:
            self._start()

    def openLocalButton_click(self):
        url = self.ui.localUrlTextBox.text()
        if url:
            QDesktopServices.openUrl(QUrl(url))

    def helpButton_click(self):
        ip = server.local_ips()[0]
        msgbox(HELP_TEXT.format(port=self.ui.portNumeric.value(), ip=ip), "Sharing over the internet",
               parent=self)

    def showPasswordCheckBox_toggled(self, on):
        self.ui.passwordTextBox.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password)

    # ------------------------------------------------------------ start / stop
    def _start(self):
        folder = self.ui.folderTextBox.text().strip()
        if not folder or not os.path.isdir(folder):
            msgbox("Choose a folder to share first.", "WebShare", icon="Warning", parent=self)
            return
        port = self.ui.portNumeric.value()
        if not server.port_free(port):
            msgbox(f"Port {port} is already in use by another program.\n"
                   "Pick a different port number and try again.", "WebShare", icon="Warning", parent=self)
            return
        password = self.ui.passwordTextBox.text()
        uploads = self.ui.uploadsCheckBox.isChecked()
        self.server = server.ShareServer(folder, port, password, uploads, log=self.bridge.log.emit)
        try:
            self.server.start()
        except OSError as e:
            self.server = None
            msgbox(f"Couldn't start sharing:\n{e}", "WebShare", icon="Error", parent=self)
            return
        self.settings.setValue("folder", folder)
        self.settings.setValue("port", port)
        self.settings.setValue("uploads", "true" if uploads else "false")

        ips = server.local_ips()
        self.ui.localUrlTextBox.setText(f"http://{ips[0]}:{port}")
        self.ui.localUrlTextBox.setToolTip("\n".join(f"http://{ip}:{port}" for ip in ips))
        self.settings.setValue("internetLink", "true" if self.ui.internetCheckBox.isChecked() else "false")
        if self.ui.internetCheckBox.isChecked():
            self.ui.publicUrlTextBox.setText("Starting secure internet link...")
            self.tunnel = tunnel.Tunnel(port, self.bridge.tunnel_url.emit, self.bridge.tunnel_error.emit,
                                        log=self.bridge.log.emit)
            self.tunnel.start()
        else:
            self.ui.publicUrlTextBox.setText("Looking up your internet address...")
            threading.Thread(target=lambda: self.bridge.public_ip.emit(server.public_ip()), daemon=True).start()

        self.started_at = time.time()
        self._set_running(True)
        extras = []
        if password:
            extras.append("password on")
        if uploads:
            extras.append("uploads on")
        self._append_log(f"Sharing {folder} on port {port}" + (f" ({', '.join(extras)})" if extras else ""))
        if len(ips) > 1:
            self._append_log("Other addresses for this computer: " + ", ".join(ips[1:]))

    def _stop(self):
        if self.tunnel:
            self.tunnel.stop()
            self.tunnel = None
        if self.server:
            self.server.stop()
            self.server = None
        self._set_running(False)
        self._append_log("Stopped sharing")

    def _set_running(self, on):
        b = self.ui.startButton
        b.setText("Stop Sharing" if on else "Start Sharing")
        b.setProperty("running", on)
        b.style().unpolish(b)
        b.style().polish(b)
        for w in (self.ui.browseButton, self.ui.portNumeric, self.ui.passwordTextBox, self.ui.uploadsCheckBox,
                  self.ui.internetCheckBox):
            w.setEnabled(not on)
        for w in (self.ui.copyLocalButton, self.ui.openLocalButton, self.ui.copyPublicButton):
            w.setEnabled(on)
        if not on:
            self.ui.localUrlTextBox.clear()
            self.ui.publicUrlTextBox.clear()
            self.timer.stop()
        else:
            self.timer.start()
        self._update_status()

    def _update_status(self):
        lbl = self.ui.statusLabel
        if not self.server:
            lbl.setText("●  Stopped")
            lbl.setStyleSheet(f"color: {theme.RED};")
            return
        up = int(time.time() - self.started_at)
        h, m, s = up // 3600, up % 3600 // 60, up % 60
        uptime = f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"
        lbl.setText(f"●  Sharing  -  running {uptime}  -  {server.human_size(self.server.bytes_sent)} sent")
        lbl.setStyleSheet(f"color: {theme.GREEN};")

    # ------------------------------------------------------------ helpers
    def _show_tunnel_url(self, url):
        if not self.server or not self.tunnel:
            return
        self.ui.publicUrlTextBox.setText(url)
        self.ui.copyPublicButton.setEnabled(True)
        self._append_log(f"Internet link ready: {url}  (give it about 10 seconds before it opens)")
        if not self.server.password:
            self._append_log("Tip: anyone with this link can see your files - consider setting a password.")

    def _show_tunnel_error(self, message):
        if not self.server or not self.tunnel:
            return
        self.ui.publicUrlTextBox.setText("Internet link not available - see Activity")
        self.ui.copyPublicButton.setEnabled(False)
        self._append_log(message)

    def _show_public_ip(self, ip):
        if not self.server or self.tunnel:
            return
        if ip:
            self.ui.publicUrlTextBox.setText(f"http://{ip}:{self.server.port}")
        else:
            self.ui.publicUrlTextBox.setText("Couldn't find it (no internet connection?)")
            self.ui.copyPublicButton.setEnabled(False)

    def _copy(self, box):
        text = box.text()
        if text.startswith("http"):
            QGuiApplication.clipboard().setText(text)
            self._append_log(f"Copied {text}")

    def _append_log(self, text):
        self.ui.logTextArea.appendPlainText(time.strftime("%H:%M:%S  ") + text)

    def closeEvent(self, event):
        if self.tunnel:
            self.tunnel.stop()
            self.tunnel = None
        if self.server:
            self.server.stop()
            self.server = None
        super().closeEvent(event)

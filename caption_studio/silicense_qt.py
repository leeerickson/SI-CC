"""
silicense_qt.py — the registration window for PySide6 apps. Needs silicense.py beside it.

At startup (after QApplication exists, before the main window):

    from silicense_qt import enforce
    status = enforce(LIC, APP_NAME)        # shows the window when needed
    if status is None:                     # trial over and the user chose Quit
        sys.exit(0)

For a "Register…" menu item:

    from silicense_qt import LicenseDialog
    LicenseDialog(LIC, APP_NAME, parent=self).exec()
"""

from __future__ import annotations

import webbrowser

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout)

from .silicense import LicenseManager, LicenseStatus


class _Busy:
    def __enter__(self):
        QApplication.setOverrideCursor(Qt.WaitCursor)

    def __exit__(self, *a):
        QApplication.restoreOverrideCursor()


class RequestDialog(QDialog):
    """Ask the website for a registration code."""

    def __init__(self, lic: LicenseManager, app_name: str, parent=None):
        super().__init__(parent)
        self.lic = lic
        self.setWindowTitle(f"{app_name} — Request a registration code")
        self.setMinimumWidth(440)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Your code will be emailed to you and will only work with this email address."))
        form = QFormLayout()
        self.name, self.email, self.msg = QLineEdit(), QLineEdit(), QPlainTextEdit()
        self.msg.setFixedHeight(80)
        self.msg.setPlaceholderText("Optional: how you'll use it")
        form.addRow("Name", self.name)
        form.addRow("Email", self.email)
        form.addRow("Message", self.msg)
        lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Cancel)
        send = bb.addButton("Send request", QDialogButtonBox.AcceptRole)
        send.setDefault(True)
        bb.accepted.connect(self._send)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _send(self):
        if not self.name.text().strip() or "@" not in self.email.text():
            QMessageBox.warning(self, self.windowTitle(), "Please enter your name and a valid email address.")
            return
        with _Busy():
            ok, msg = self.lic.request_license(self.name.text().strip(), self.email.text().strip(), self.msg.toPlainText())
        (QMessageBox.information if ok else QMessageBox.warning)(self, self.windowTitle(), msg)
        if ok:
            self.accept()


class LicenseDialog(QDialog):
    def __init__(self, lic: LicenseManager, app_name: str, parent=None, quit_label: str | None = None):
        super().__init__(parent)
        self.lic, self.app_name = lic, app_name
        self.setWindowTitle(f"Register {app_name}")
        self.setMinimumWidth(520)
        st = lic.status()

        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        head = QLabel(app_name)
        f = head.font()
        f.setPointSizeF(f.pointSizeF() * 1.5)
        f.setBold(True)
        head.setFont(f)
        lay.addWidget(head)

        self.state = QLabel(st.message)
        self.state.setWordWrap(True)
        lay.addWidget(self.state)

        form = QFormLayout()
        self.email = QLineEdit(st.email)
        self.email.setPlaceholderText("The email address your code was sent to")
        self.code = QPlainTextEdit()
        self.code.setPlaceholderText("Paste your registration code")
        self.code.setFixedHeight(72)
        mono = QFont("Consolas")
        mono.setStyleHint(QFont.Monospace)
        self.code.setFont(mono)
        form.addRow("Email", self.email)
        form.addRow("Code", self.code)
        lay.addLayout(form)

        links = QHBoxLayout()
        if lic.buy_url:
            b = QPushButton(lic.buy_label)
            b.clicked.connect(lambda: webbrowser.open(lic.buy_url))
            links.addWidget(b)
        if lic.server_url:
            r = QPushButton("Request a code…")
            r.clicked.connect(lambda: RequestDialog(lic, app_name, self).exec())
            links.addWidget(r)
            lost = QPushButton("Lost your code?")
            lost.clicked.connect(self._lost)
            links.addWidget(lost)
        paste = QPushButton("Paste")
        paste.clicked.connect(lambda: self.code.setPlainText(QGuiApplication.clipboard().text().strip()))
        links.addWidget(paste)
        links.addStretch(1)
        for i in range(links.count()):
            b = links.itemAt(i).widget()
            if isinstance(b, QPushButton):
                b.setAutoDefault(False)   # Enter / highlight belongs to Register
        lay.addLayout(links)

        bb = QDialogButtonBox()
        reg = bb.addButton("Register", QDialogButtonBox.AcceptRole)
        reg.setDefault(True)
        reg.clicked.connect(self._register)
        if st.licensed:
            un = bb.addButton("Remove registration", QDialogButtonBox.ResetRole)
            un.clicked.connect(self._unregister)
        if quit_label is None:
            quit_label = {"trial": f"Continue trial ({st.days_left} day{'s' if st.days_left != 1 else ''} left)",
                          "licensed": "Close"}.get(st.state, "Quit")
        close = bb.addButton(quit_label, QDialogButtonBox.RejectRole)
        close.clicked.connect(self.reject)
        lay.addWidget(bb)

    def _register(self):
        with _Busy():
            ok, msg = self.lic.activate(self.email.text(), self.code.toPlainText())
        if ok:
            QMessageBox.information(self, self.windowTitle(), f"{msg}\n\n{self.lic.status().message}")
            self.accept()
        else:
            QMessageBox.warning(self, self.windowTitle(), msg)

    def _unregister(self):
        if QMessageBox.question(self, self.windowTitle(), "Remove the registration from this computer?") == QMessageBox.Yes:
            self.lic.deactivate()
            self.reject()

    def _lost(self):
        email = self.email.text().strip()
        if "@" not in email:
            QMessageBox.information(self, self.windowTitle(), "Type your email address in the Email box first.")
            return
        with _Busy():
            ok, msg = self.lic.resend_codes(email)
        (QMessageBox.information if ok else QMessageBox.warning)(self, self.windowTitle(), msg)


def enforce(lic: LicenseManager, app_name: str, parent=None, nag_during_trial: bool = True) -> LicenseStatus | None:
    """Call once at startup. Returns the status the app should run with, or None if it should exit."""
    lic.recheck_in_background()
    st = lic.status()
    if st.licensed:
        return st
    if st.state == "trial":
        if nag_during_trial:
            LicenseDialog(lic, app_name, parent).exec()
        return lic.status()
    # trial over, or a timed license ran out: registering is the only way on
    while True:
        if LicenseDialog(lic, app_name, parent).exec() != QDialog.Accepted:
            return None
        st = lic.status()
        if st.allowed:
            return st

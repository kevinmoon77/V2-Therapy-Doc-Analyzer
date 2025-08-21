import os
import sys
import threading
import requests
import base64
import fitz
import pytesseract

from PIL import Image

from PyQt6.QtWidgets import (
    QApplication, QWidget, QDialog, QLabel, QLineEdit, QPushButton,
    QVBoxLayout, QHBoxLayout, QTextEdit, QListWidget, QFileDialog,
    QMessageBox, QProgressBar
)
from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QFont, QTextCursor

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

API_USERNAME = None
API_PASSWORD = None
API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8000")
SECRET_KEY = None

HTTP_TIMEOUT = int(os.getenv("HTTP_TIMEOUT", "60"))

_tesseract_checked = False
_tesseract_available = True

primary_style = "background-color: #007BFF; color: white; font-weight: bold; padding: 8px 15px;"
destructive_style = "background-color: #DC3545; color: white; font-weight: bold; padding: 8px 15px;"


def extract_text_with_ocr(pdf_path):
    doc = fitz.open(pdf_path)
    try:
        text = ""
        for page in doc:
            page_text = page.get_text()
            if page_text.strip():
                text += page_text
            else:
                # Use higher DPI for better OCR quality without excessive memory use
                pix = page.get_pixmap(dpi=200)
                img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                try:
                    global _tesseract_checked, _tesseract_available
                    if not _tesseract_checked:
                        try:
                            _ = pytesseract.get_tesseract_version()
                            _tesseract_available = True
                        except Exception:
                            _tesseract_available = False
                            QTimer.singleShot(0, lambda: QMessageBox.warning(None, "OCR Warning", "Tesseract not found. OCR will be skipped for image-only PDFs."))
                        _tesseract_checked = True
                    if _tesseract_available:
                        text += pytesseract.image_to_string(img)
                    else:
                        text += ""
                except Exception:
                    # Tesseract might be missing or OCR failed; continue without crashing
                    text += ""
        return text
    finally:
        try:
            doc.close()
        except Exception:
            pass


def encrypt_payload(plain_text):
    global SECRET_KEY
    if SECRET_KEY is None:
        raise ValueError("Secret key not set. Please login first.")
    iv = os.urandom(16)
    cipher = Cipher(algorithms.AES(SECRET_KEY), modes.CBC(iv))
    encryptor = cipher.encryptor()
    padder = padding.PKCS7(algorithms.AES.block_size).padder()
    padded = padder.update(plain_text.encode()) + padder.finalize()
    encrypted = encryptor.update(padded) + encryptor.finalize()
    return base64.b64encode(iv + encrypted).decode()


class LoginDialog(QDialog):
    def __init__(self):
        super().__init__()
        self.success = False
        self.setWindowTitle("Login")
        layout = QVBoxLayout()
        layout.addWidget(QLabel("Username"))
        self.username_edit = QLineEdit()
        layout.addWidget(self.username_edit)
        layout.addWidget(QLabel("Password"))
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(self.password_edit)
        self.login_btn = QPushButton("Login")
        self.login_btn.setStyleSheet(primary_style)
        self.login_btn.clicked.connect(self.try_login)
        layout.addWidget(self.login_btn)
        self.setLayout(layout)

    def try_login(self):
        global API_USERNAME, API_PASSWORD, SECRET_KEY
        API_USERNAME = self.username_edit.text()
        API_PASSWORD = self.password_edit.text()
        try:
            r = requests.get(f"{API_BASE_URL}/health", auth=(API_USERNAME, API_PASSWORD), timeout=HTTP_TIMEOUT)
            r.raise_for_status()
            data = r.json()
            if "aes_key_b64" in data:
                SECRET_KEY = base64.b64decode(data["aes_key_b64"])
            else:
                QMessageBox.warning(self, "Login Failed", "AES key not returned by backend.")
                return
            self.success = True
            self.accept()
        except Exception as e:
            QMessageBox.warning(self, "Login Failed", f"Could not login: {str(e)}")


class ChangePasswordDialog(QDialog):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Change Password")
        layout = QVBoxLayout()
        layout.addWidget(QLabel("Current Password"))
        self.current_pw = QLineEdit()
        self.current_pw.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(self.current_pw)
        layout.addWidget(QLabel("New Password"))
        self.new_pw = QLineEdit()
        self.new_pw.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(self.new_pw)
        layout.addWidget(QLabel("Confirm New Password"))
        self.confirm_pw = QLineEdit()
        self.confirm_pw.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(self.confirm_pw)
        self.change_btn = QPushButton("Change Password")
        self.change_btn.setStyleSheet(primary_style)
        self.change_btn.clicked.connect(self.change_password)
        layout.addWidget(self.change_btn)
        self.setLayout(layout)

    def change_password(self):
        global API_USERNAME
        if self.new_pw.text() != self.confirm_pw.text():
            QMessageBox.warning(self, "Error", "New passwords do not match")
            return
        try:
            resp = requests.post(
                f"{API_BASE_URL}/change_password",
                params={"new_password": self.new_pw.text()},
                auth=(API_USERNAME, self.current_pw.text()),
                timeout=HTTP_TIMEOUT,
            )
            resp.raise_for_status()
            QMessageBox.information(self, "Success", "Password changed successfully")
            self.accept()
        except Exception as e:
            QMessageBox.warning(self, "Error", f"Failed to change password: {str(e)}")


class ChatWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AI Chat Interaction")
        layout = QVBoxLayout()
        self.chat_history = QTextEdit()
        self.chat_history.setReadOnly(True)
        self.chat_history.setFont(QFont("Consolas", 10))
        layout.addWidget(self.chat_history)
        self.input_line = QLineEdit()
        layout.addWidget(self.input_line)
        self.send_btn = QPushButton("Send")
        self.send_btn.setStyleSheet(primary_style)
        self.send_btn.setDefault(True)
        self.send_btn.clicked.connect(self.send_message)
        layout.addWidget(self.send_btn)
        self.input_line.returnPressed.connect(self.send_message)
        self.setLayout(layout)

    def send_message(self):
        user_msg = self.input_line.text().strip()
        if user_msg:
            self.append_message("User", user_msg)
            self.input_line.clear()
            threading.Thread(target=self.get_ai_response, args=(user_msg,), daemon=True).start()

    def get_ai_response(self, prompt):
        try:
            url = f"{API_BASE_URL}/chat"
            headers = {"Content-Type": "application/json"}
            payload = {"input": prompt}
            response = requests.post(url, json=payload, headers=headers,
                                     auth=(API_USERNAME, API_PASSWORD), timeout=HTTP_TIMEOUT)
            response.raise_for_status()
            data = response.json()
            ai_text = data.get("response", "[No response]")
        except Exception as e:
            ai_text = f"[AI chat error: {e}]"
        self.append_message("AI", ai_text)

    def append_message(self, sender, message):
        formatted = f"{sender}: {message}"

        def update_chat():
            self.chat_history.append(formatted)
            self.chat_history.moveCursor(QTextCursor.MoveOperation.End)

        QTimer.singleShot(0, update_chat)


class ListPanel(QWidget):
    def __init__(self, title="Items"):
        super().__init__()
        layout = QVBoxLayout()
        self.title_label = QLabel(title)
        font = QFont()
        font.setBold(True)
        self.title_label.setFont(font)
        layout.addWidget(self.title_label)
        self.list_widget = QListWidget()
        layout.addWidget(self.list_widget)
        self.setLayout(layout)

    def add_items(self, items):
        for item in items:
            self.list_widget.addItem(item)

    def clear_items(self):
        self.list_widget.clear()

    def get_all_items(self):
        return [self.list_widget.item(i).text() for i in range(self.list_widget.count())]


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Clinical Document Analyzer & AI Chat")
        self.setMinimumSize(1000, 800)

        self.analysis_stop_flag = threading.Event()
        self.current_rubrics = []
        self.current_reports = []
        self.analysis_thread = None
        self.full_report_text = ""

        main_layout = QVBoxLayout()

        self.status_label = QLabel("Idle")
        self.status_label.setStyleSheet("background-color: #ADD8E6; padding:10px; font-weight:bold; font-size:16px;")
        main_layout.addWidget(self.status_label)

        btn_layout = QHBoxLayout()
        self.start_btn = QPushButton("Start Analysis")
        self.start_btn.setStyleSheet(primary_style)
        btn_layout.addWidget(self.start_btn)

        self.cancel_btn = QPushButton("Cancel Analysis")
        self.cancel_btn.setStyleSheet(destructive_style)
        self.cancel_btn.setEnabled(False)
        btn_layout.addWidget(self.cancel_btn)
        main_layout.addLayout(btn_layout)

        self.progress_bar = QProgressBar()
        main_layout.addWidget(self.progress_bar)

        lists_layout = QHBoxLayout()
        self.rubric_panel = ListPanel("Loaded Rubrics")
        lists_layout.addWidget(self.rubric_panel)
        self.report_panel = ListPanel("Uploaded Reports")
        lists_layout.addWidget(self.report_panel)
        main_layout.addLayout(lists_layout)

        load_btn_layout = QHBoxLayout()
        self.load_rubric_btn = QPushButton("Load Rubrics")
        self.load_rubric_btn.setStyleSheet(primary_style)
        load_btn_layout.addWidget(self.load_rubric_btn)
        self.remove_rubric_btn = QPushButton("Remove Rubrics")
        self.remove_rubric_btn.setStyleSheet(destructive_style)
        load_btn_layout.addWidget(self.remove_rubric_btn)
        self.load_report_btn = QPushButton("Load Reports")
        self.load_report_btn.setStyleSheet(primary_style)
        load_btn_layout.addWidget(self.load_report_btn)
        self.remove_report_btn = QPushButton("Remove Reports")
        self.remove_report_btn.setStyleSheet(destructive_style)
        load_btn_layout.addWidget(self.remove_report_btn)
        main_layout.addLayout(load_btn_layout)

        self.chat_window = ChatWindow()
        main_layout.addWidget(self.chat_window, stretch=2)

        save_print_layout = QHBoxLayout()
        self.save_btn = QPushButton("Save Report")
        self.save_btn.setStyleSheet(primary_style)
        save_print_layout.addWidget(self.save_btn)
        self.print_btn = QPushButton("Print Report")
        self.print_btn.setStyleSheet(primary_style)
        save_print_layout.addWidget(self.print_btn)
        main_layout.addLayout(save_print_layout)

        self.change_pw_btn = QPushButton("Change Password")
        self.change_pw_btn.setStyleSheet(primary_style)
        main_layout.addWidget(self.change_pw_btn)

        self.setLayout(main_layout)
        self.setAcceptDrops(True)

        # Connect signals
        self.start_btn.clicked.connect(self.start_analysis)
        self.cancel_btn.clicked.connect(self.cancel_analysis)
        self.load_rubric_btn.clicked.connect(self.load_rubrics)
        self.remove_rubric_btn.clicked.connect(self.remove_rubrics)
        self.load_report_btn.clicked.connect(self.load_reports)
        self.remove_report_btn.clicked.connect(self.remove_reports)
        self.save_btn.clicked.connect(self.save_report)
        self.print_btn.clicked.connect(self.print_report)
        self.change_pw_btn.clicked.connect(self.change_password)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = []
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if path.lower().endswith('.pdf') and os.path.isfile(path):
                paths.append(path)
        if paths:
            self.add_reports(paths)

    def add_reports(self, files):
        self.current_reports.extend(files)
        self.report_panel.add_items(files)
        self.chat_window.append_message("System", f"Reports added: {', '.join(files)}")

    def load_rubrics(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Select Rubrics", "", "Text Files (*.txt);;All Files (*)")
        if files:
            self.current_rubrics.extend(files)
            self.rubric_panel.add_items(files)
            self.chat_window.append_message("System", f"Loaded rubrics: {', '.join(files)}")

    def remove_rubrics(self):
        self.current_rubrics.clear()
        self.rubric_panel.clear_items()
        self.chat_window.append_message("System", "All rubrics removed")

    def load_reports(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Select Reports", "", "PDF Files (*.pdf);;All Files (*)")
        if files:
            self.current_reports.extend(files)
            self.report_panel.add_items(files)
            self.chat_window.append_message("System", f"Loaded reports: {', '.join(files)}")

    def remove_reports(self):
        self.current_reports.clear()
        self.report_panel.clear_items()
        self.chat_window.append_message("System", "All reports removed")

    def start_analysis(self):
        if self.analysis_thread and self.analysis_thread.is_alive():
            QMessageBox.warning(self, "Warning", "Analysis already running!")
            return
        if not self.current_reports:
            QMessageBox.warning(self, "Warning", "Please load reports first.")
            return

        self.analysis_stop_flag.clear()
        self.status_label.setText("Analysis Running...")
        self.status_label.setStyleSheet("background-color: #90EE90; padding: 10px; font-weight: bold; font-size: 16px;")
        self.progress_bar.setValue(0)
        self.cancel_btn.setEnabled(True)
        self.start_btn.setEnabled(False)

        self.analysis_thread = threading.Thread(target=self._analysis_thread, daemon=True)
        self.analysis_thread.start()

    def _analysis_thread(self):
        try:
            # Extract text from reports in background
            self.update_progress_text("Extracting text from reports...")
            aggregated_text = ""
            total_reports = len(self.current_reports)
            for index, pdf_path in enumerate(self.current_reports, start=1):
                if self.analysis_stop_flag.is_set():
                    self.update_progress_text("Analysis canceled.")
                    return
                self.chat_window.append_message("System", f"Extracting text from: {os.path.basename(pdf_path)}")
                try:
                    extracted = extract_text_with_ocr(pdf_path)
                except Exception as e:
                    extracted = ""
                    self.chat_window.append_message("System", f"Failed to extract text from {pdf_path}: {e}")
                aggregated_text += extracted + "\n\n"
                progress_value = int(10 + (index / max(total_reports, 1)) * 50)
                self.update_progress(progress_value)

            if self.analysis_stop_flag.is_set():
                self.update_progress_text("Analysis canceled.")
                return

            self.update_progress_text("Encrypting report text...")
            encrypted_text = encrypt_payload(aggregated_text)

            if self.analysis_stop_flag.is_set():
                self.update_progress_text("Analysis canceled.")
                return

            self.update_progress_text("Sending analysis request...")
            response = requests.post(
                f"{API_BASE_URL}/analyze",
                json={"encrypted_note_text": [encrypted_text]},
                auth=(API_USERNAME, API_PASSWORD),
                timeout=HTTP_TIMEOUT,
            )

            if self.analysis_stop_flag.is_set():
                self.update_progress_text("Analysis canceled.")
                return

            response.raise_for_status()
            resp_json = response.json()
            summary = self.build_summary_from_response(resp_json)
            self.chat_window.append_message("AI", summary)

            self.update_progress_text("Analysis complete.")
            self.update_progress(100)

        except Exception as e:
            self.chat_window.append_message("System", f"Analysis failed: {str(e)}")
            self.update_progress_text("Analysis failed.")
        finally:
            self.cancel_btn.setEnabled(False)
            self.start_btn.setEnabled(True)

    def build_summary_from_response(self, resp_json):
        try:
            results = resp_json.get("results", [])
            lines = []
            for i, result in enumerate(results, 1):
                lines.append(f"Report #{i} Analysis:")
                for label, prob in result.get("predictions", {}).items():
                    binary = result.get("binary_labels", {}).get(label, 0)
                    status = "YES" if binary == 1 else "NO"
                    lines.append(f" - {label}: {status} ({prob:.2f})")
                lines.append("")
            return "\n".join(lines)
        except Exception as e:
            return f"Failed to parse analysis results: {e}"

    def cancel_analysis(self):
        self.analysis_stop_flag.set()
        self.status_label.setText("Analysis Canceled")
        self.status_label.setStyleSheet("background-color: #F08080; padding: 10px; font-weight: bold; font-size: 16px;")
        self.cancel_btn.setEnabled(False)
        self.start_btn.setEnabled(True)

    def update_progress(self, value):
        QTimer.singleShot(0, lambda: self.progress_bar.setValue(value))

    def update_progress_text(self, text):
        QTimer.singleShot(0, lambda: self.status_label.setText(text))

    def save_report(self):
        filename, _ = QFileDialog.getSaveFileName(self, "Save Report", "", "Text Files (*.txt);;All Files (*)")
        if filename:
            try:
                with open(filename, "w", encoding="utf-8") as f:
                    f.write(self.chat_window.chat_history.toPlainText())
                QMessageBox.information(self, "Save", f"Report saved to {filename}")
            except Exception as e:
                QMessageBox.critical(self, "Error", f"Failed to save report: {e}")

    def print_report(self):
        QMessageBox.information(self, "Print", "Print functionality is not implemented.")

    def change_password(self):
        dlg = ChangePasswordDialog()
        dlg.exec()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    login = LoginDialog()
    if login.exec() == QDialog.DialogCode.Accepted and login.success:
        window = MainWindow()
        window.show()
        sys.exit(app.exec())
    else:
        sys.exit()

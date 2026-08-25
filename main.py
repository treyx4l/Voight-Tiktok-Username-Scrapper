import os
import re
import asyncio
import csv
from pathlib import Path

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QIcon, QFont
from PyQt6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextEdit,
    QProgressBar
)
from playwright.async_api import async_playwright

# --- Scraper Worker Thread ---
class ScraperThread(QThread):
    log_signal = pyqtSignal(str)
    finished_signal = pyqtSignal(int, str)  # count, file_path

    def __init__(self, tiktok_url):
        super().__init__()
        self.tiktok_url = tiktok_url
        self.is_running = True
        self.usernames = set()

    def run(self):
        asyncio.run(self.scrape())

    async def handle_response(self, response):
        # Intercept TikTok internal comment network endpoints
        if "comment" in response.url and "list" in response.url:
            try:
                data = await response.json()
                comments = data.get("comments", []) or []
                added_count = 0
                for c in comments:
                    user_info = c.get("user", {})
                    unique_id = user_info.get("unique_id")  # User's @handle
                    if unique_id and unique_id not in self.usernames:
                        self.usernames.add(unique_id)
                        added_count += 1
                if added_count > 0:
                    self.log_signal.emit(f"[API Intercepted] Captured +{added_count} new handles (Total: {len(self.usernames)})")
            except Exception:
                pass

    def get_clean_filename(self, final_url):
        match = re.search(r'@([\w\.-]+)', final_url)
        if match:
            clean_name = match.group(1)
        else:
            clean_name = re.sub(r'[^a-zA-Z0-9]', '_', final_url.replace("https://", "").replace("http://", ""))
            clean_name = clean_name[:25]
        
        return f"{clean_name}.csv"

    async def scrape(self):
        self.log_signal.emit("Launching browser window...")
        output_dir = Path("usernames")
        output_dir.mkdir(exist_ok=True)

        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=False,
                args=["--start-maximized", "--disable-blink-features=AutomationControlled"]
            )
            context = await browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
                viewport={"width": 1280, "height": 800}
            )
            page = await context.new_page()
            
            # Attach network listener
            page.on("response", self.handle_response)

            self.log_signal.emit(f"Navigating to video target: {self.tiktok_url}")
            try:
                await page.goto(self.tiktok_url, wait_until="domcontentloaded", timeout=60000)
                await asyncio.sleep(4)

                final_url = page.url
                filename = self.get_clean_filename(final_url)
                output_filepath = output_dir / filename

                # --- STEP 1: OPEN COMMENT SECTION ---
                self.log_signal.emit("Attempting to open comment section...")
                
                # Common selectors for TikTok's comment button
                comment_btn_selectors = [
                    '[data-e2e="comment-icon"]',
                    '[aria-label*="comment"]',
                    'button:has(svg path[d*="M20"])',
                    'span[data-e2e="comment-icon"]'
                ]
                
                clicked_comment = False
                for selector in comment_btn_selectors:
                    if await page.is_visible(selector):
                        await page.click(selector)
                        clicked_comment = True
                        self.log_signal.emit("Clicked comment icon!")
                        break

                if not clicked_comment:
                    # Fallback: Click on right panel near typical comment icon location
                    self.log_signal.emit("Comment button not explicitly found, clicking video right panel...")
                    await page.mouse.click(1150, 450)

                await asyncio.sleep(2)

                # --- STEP 2: TARGET & SCROLL COMMENT PANEL ---
                self.log_signal.emit("Targeting comment container for scrolling...")

                # Selector for comment list container
                comment_container_selectors = [
                    '[class*="DivCommentListContainer"]',
                    '[class*="DivCommentContainer"]',
                    '[data-e2e="search-comment-container"]',
                    '[class*="CommentList"]'
                ]

                comment_box = None
                for selector in comment_container_selectors:
                    element = page.locator(selector).first
                    if await element.count() > 0 and await element.is_visible():
                        comment_box = element
                        break

                if comment_box:
                    # Hover over the comment box before scrolling
                    box_bounds = await comment_box.bounding_box()
                    if box_bounds:
                        center_x = box_bounds["x"] + (box_bounds["width"] / 2)
                        center_y = box_bounds["y"] + (box_bounds["height"] / 2)
                        await page.mouse.move(center_x, center_y)
                        self.log_signal.emit("Positioned cursor over comment panel.")
                else:
                    # Fallback hover position (right side of video interface)
                    await page.mouse.move(950, 500)

                self.log_signal.emit("Scrolling comment section...")
                for i in range(500):
                    if not self.is_running:
                        self.log_signal.emit("Stop signal received. Saving captured usernames...")
                        break
                    
                    # Scroll down inside comment container area
                    await page.mouse.wheel(0, 1500)
                    await asyncio.sleep(0.8)

            except Exception as e:
                self.log_signal.emit(f"Error encountered: {str(e)}")
            finally:
                await browser.close()

        # Save extracted usernames
        filename = filename if 'filename' in locals() else "tiktok_usernames.csv"
        output_filepath = output_dir / filename

        with open(output_filepath, mode="w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow(["Username"])
            for user in sorted(self.usernames):
                writer.writerow([f"@{user}"])

        self.finished_signal.emit(len(self.usernames), str(output_filepath))

    def stop(self):
        self.is_running = False


# --- Modern Desktop App GUI ---
class VoightApp(QMainWindow):
    def __init__(self):
        super().__init__()

        self.setWindowTitle("Voight TikTok UsernameScrapper")
        self.resize(720, 580)

        if os.path.exists("logo.png"):
            self.setWindowIcon(QIcon("logo.png"))

        self.init_ui()
        self.apply_dark_theme()

    def init_ui(self):
        main_widget = QWidget()
        layout = QVBoxLayout(main_widget)
        layout.setContentsMargins(25, 25, 25, 25)
        layout.setSpacing(15)

        header_layout = QHBoxLayout()
        title_label = QLabel("Voight TikTok UsernameScrapper")
        title_label.setFont(QFont("Segoe UI", 16, QFont.Weight.Bold))
        header_layout.addWidget(title_label)
        header_layout.addStretch()
        layout.addLayout(header_layout)

        url_label = QLabel("TikTok Video Link:")
        url_label.setFont(QFont("Segoe UI", 10, QFont.Weight.Medium))
        layout.addWidget(url_label)

        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("https://vt.tiktok.com/... or https://www.tiktok.com/@user/video/...")
        self.url_input.setMinimumHeight(40)
        layout.addWidget(self.url_input)

        btn_layout = QHBoxLayout()
        
        self.start_btn = QPushButton("Start Scraping")
        self.start_btn.setMinimumHeight(42)
        self.start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_btn.clicked.connect(self.start_scraping)

        self.stop_btn = QPushButton("Stop & Save")
        self.stop_btn.setMinimumHeight(42)
        self.stop_btn.setDisabled(True)
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_btn.clicked.connect(self.stop_scraping)

        btn_layout.addWidget(self.start_btn)
        btn_layout.addWidget(self.stop_btn)
        layout.addLayout(btn_layout)

        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedHeight(6)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.hide()
        layout.addWidget(self.progress_bar)

        log_label = QLabel("Activity Log:")
        log_label.setFont(QFont("Segoe UI", 10, QFont.Weight.Medium))
        layout.addWidget(log_label)

        self.log_output = QTextEdit()
        self.log_output.setReadOnly(True)
        layout.addWidget(self.log_output)

        self.setCentralWidget(main_widget)

    def apply_dark_theme(self):
        self.setStyleSheet("""
            QMainWindow {
                background-color: #0F172A;
            }
            QWidget {
                color: #F8FAFC;
                font-family: 'Segoe UI', sans-serif;
            }
            QLineEdit {
                background-color: #1E293B;
                border: 1px solid #334155;
                border-radius: 8px;
                padding: 0 12px;
                color: #F8FAFC;
            }
            QLineEdit:focus {
                border: 1px solid #3B82F6;
            }
            QPushButton {
                background-color: #2563EB;
                color: white;
                border-radius: 8px;
                font-weight: bold;
                border: none;
            }
            QPushButton:hover {
                background-color: #3D7AEC;
            }
            QPushButton:disabled {
                background-color: #334155;
                color: #94A3B8;
            }
            QTextEdit {
                background-color: #020617;
                border: 1px solid #1E293B;
                border-radius: 8px;
                padding: 8px;
                font-family: 'Consolas', monospace;
                color: #38BDF8;
            }
            QProgressBar {
                background-color: #1E293B;
                border-radius: 3px;
            }
            QProgressBar::chunk {
                background-color: #3B82F6;
                border-radius: 3px;
            }
        """)

    def log(self, message):
        self.log_output.append(f"• {message}")

    def start_scraping(self):
        url = self.url_input.text().strip()
        if not url:
            self.log("Please enter a valid TikTok video URL first.")
            return

        self.start_btn.setDisabled(True)
        self.stop_btn.setEnabled(True)
        self.url_input.setDisabled(True)
        self.progress_bar.show()

        self.log_output.clear()
        self.log("Initializing scraper process...")

        self.worker = ScraperThread(url)
        self.worker.log_signal.connect(self.log)
        self.worker.finished_signal.connect(self.on_scraping_finished)
        self.worker.start()

    def stop_scraping(self):
        if hasattr(self, 'worker') and self.worker.isRunning():
            self.log("Stop requested... completing current batch...")
            self.worker.stop()
            self.stop_btn.setDisabled(True)

    def on_scraping_finished(self, count, filepath):
        self.progress_bar.hide()
        self.start_btn.setEnabled(True)
        self.stop_btn.setDisabled(True)
        self.url_input.setEnabled(True)

        self.log(f"Process complete! Total unique usernames saved: {count}")
        self.log(f"Saved to file: {filepath}")


if __name__ == "__main__":
    app = QApplication([])
    window = VoightApp()
    window.show()
    app.exec()
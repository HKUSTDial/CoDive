"""Capture genuine PyQt6 Spreadsheet Workbook + real Nano-Skydive SkydiveOverlay HUD demo states."""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

from PyQt6.QtCore import QPointF, QRect, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from nano_skydive.overlay import SkydiveOverlay
from nano_skydive.protocol import AgentState, MonitorRect, OverlayEvent

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "assets" / "_build_audio" / "real_demos"

ROWS = [
    ("North America", "Enterprise", 52, 61, 68, 79),
    ("APAC", "Cloud Suite", 58, 67, 78, 92),
    ("Europe", "Enterprise", 38, 44, 49, 54),
    ("LATAM", "Growth", 16, 20, 24, 31),
    ("MEA", "Cloud Suite", 12, 15, 19, 23),
]


class ChartCanvas(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.mode = "empty"  # empty | line | bar | pivot
        self.setMinimumSize(460, 410)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        p.setBrush(QColor("#ffffff"))
        p.setPen(QPen(QColor("#cbd5e1"), 1.5))
        p.drawRoundedRect(QRectF(2, 2, w - 4, h - 4), 12, 12)

        if self.mode == "empty":
            p.setPen(QColor("#94a3b8"))
            p.setFont(QFont("Segoe UI", 12))
            p.drawText(QRectF(0, 0, w, h), Qt.AlignmentFlag.AlignCenter, "Chart / Pivot Preview Area\n(Waiting for analysis)")
            p.end()
            return

        if self.mode == "pivot":
            p.setPen(QColor("#0f172a"))
            p.setFont(QFont("Segoe UI", 13, QFont.Weight.Bold))
            p.drawText(QRectF(24, 18, w - 48, 30), Qt.AlignmentFlag.AlignVCenter, "📊 PivotTable — Revenue by Region")
            piv = [("APAC", "$295K", 0.95, "#10b981"), ("North America", "$260K", 0.84, "#0284c7"),
                   ("Europe", "$185K", 0.60, "#6366f1"), ("LATAM", "$91K", 0.30, "#f59e0b"), ("MEA", "$69K", 0.23, "#64748b")]
            for i, (reg, val, ratio, col) in enumerate(piv):
                y = 72 + i * 62
                p.setPen(QColor("#334155"))
                p.setFont(QFont("Segoe UI", 11, QFont.Weight.DemiBold))
                p.drawText(QRectF(24, y, 140, 24), Qt.AlignmentFlag.AlignVCenter, reg)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#f1f5f9"))
                p.drawRoundedRect(QRectF(165, y + 3, w - 265, 22), 6, 6)
                p.setBrush(QColor(col))
                p.drawRoundedRect(QRectF(165, y + 3, (w - 265) * ratio, 22), 6, 6)
                p.setPen(QColor("#0f172a"))
                p.drawText(QRectF(w - 90, y, 70, 24), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, val)
            p.end()
            return

        # Line or Bar Chart for Q1-Q4 Totals [176, 207, 238, 279]
        totals = [176, 207, 238, 279]
        labels = ["Q1", "Q2", "Q3", "Q4"]
        p.setPen(QColor("#0f172a"))
        p.setFont(QFont("Segoe UI", 13, QFont.Weight.Bold))
        title = "📈 Q1–Q4 Revenue Trend ($900K Total)" if self.mode == "line" else "📊 Q1–Q4 Quarterly Revenue (Bar Chart)"
        p.drawText(QRectF(24, 18, w - 48, 30), Qt.AlignmentFlag.AlignVCenter, title)

        gx, gy, gw, gh = 56.0, 74.0, w - 92.0, h - 134.0
        p.setPen(QPen(QColor("#e2e8f0"), 1.2))
        for k in range(5):
            yy = gy + gh * (k / 4.0)
            p.drawLine(QPointF(gx, yy), QPointF(gx + gw, yy))

        pts: list[QPointF] = []
        for i, val in enumerate(totals):
            cx = gx + gw * ((i + 0.5) / 4.0)
            bh = (val / 310.0) * gh
            cy = gy + gh - bh
            pts.append(QPointF(cx, cy))
            if self.mode == "bar":
                grad = QLinearGradient(cx, cy, cx, gy + gh)
                grad.setColorAt(0, QColor("#0284c7"))
                grad.setColorAt(1, QColor("#38bdf8"))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(grad)
                p.drawRoundedRect(QRectF(cx - 28, cy, 56, bh), 7, 7)
            p.setPen(QColor("#475569"))
            p.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
            p.drawText(QRectF(cx - 30, gy + gh + 10, 60, 24), Qt.AlignmentFlag.AlignCenter, labels[i])
            p.setPen(QColor("#0f172a"))
            p.drawText(QRectF(cx - 36, cy - 26, 72, 22), Qt.AlignmentFlag.AlignCenter, f"${val}K")

        if self.mode == "line":
            area = QPolygonF([QPointF(pts[0].x(), gy + gh), *pts, QPointF(pts[-1].x(), gy + gh)])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(56, 189, 248, 45))
            p.drawPolygon(area)
            p.setPen(QPen(QColor("#0284c7"), 3.5))
            for i in range(len(pts) - 1):
                p.drawLine(pts[i], pts[i + 1])
            p.setBrush(QColor("#ffffff"))
            for pt in pts:
                p.drawEllipse(pt, 6, 6)
        p.end()


class DataSheetWindow(QWidget):
    """Authentic native PyQt6 Excel-like Desktop Workbook used to capture real HUD operation states."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(1360, 740)
        self.setStyleSheet("background: #f8fafc; color: #0f172a; font-family: 'Segoe UI';")

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Window Titlebar
        tbar = QFrame()
        tbar.setFixedHeight(44)
        tbar.setStyleSheet("background: #0f172a; color: #f8fafc;")
        tl = QHBoxLayout(tbar)
        tl.setContentsMargins(18, 0, 18, 0)
        dots = QLabel("●  ●  ●")
        dots.setStyleSheet("color: #38bdf8; font-size: 14px;")
        title = QLabel("DataSheet Studio — Q4_Global_Revenue.xlsx")
        title.setFont(QFont("Segoe UI", 11, QFont.Weight.DemiBold))
        tl.addWidget(dots)
        tl.addSpacing(12)
        tl.addWidget(title)
        tl.addStretch()
        root.addWidget(tbar)

        # Ribbon Toolbar
        ribbon = QFrame()
        ribbon.setFixedHeight(64)
        ribbon.setStyleSheet("background: #ffffff; border-bottom: 1px solid #cbd5e1;")
        rl = QHBoxLayout(ribbon)
        rl.setContentsMargins(20, 10, 20, 10)
        rl.setSpacing(12)

        def btn(label: str, accent: str = "#e2e8f0", fg: str = "#0f172a") -> QPushButton:
            b = QPushButton(label)
            b.setFixedHeight(40)
            b.setStyleSheet(
                f"background: {accent}; color: {fg}; border: 1px solid #94a3b8; "
                "border-radius: 8px; padding: 0 18px; font-size: 13px; font-weight: 600;"
            )
            return b

        self.btn_autosum = btn("∑ AutoSum Totals", "#e0f2fe", "#0369a1")
        self.btn_line = btn("📈 Line Chart")
        self.btn_bar = btn("📊 Bar Chart")
        self.btn_pivot = btn("⊞ PivotTable", "#ecfdf5", "#047857")
        self.btn_region = btn("✓ Group: Region")
        self.btn_export = btn("📤 Export PDF...", "#fef3c7", "#b45309")

        for b in (self.btn_autosum, self.btn_line, self.btn_bar, self.btn_pivot, self.btn_region, self.btn_export):
            rl.addWidget(b)
        rl.addStretch()
        root.addWidget(ribbon)

        # Formula Bar
        fbar = QFrame()
        fbar.setFixedHeight(38)
        fbar.setStyleSheet("background: #f1f5f9; border-bottom: 1px solid #cbd5e1;")
        fl = QHBoxLayout(fbar)
        fl.setContentsMargins(20, 4, 20, 4)
        self.fx_label = QLabel("fx   Select cells or run AutoSum")
        self.fx_label.setStyleSheet("font-family: Consolas; font-size: 13px; color: #334155;")
        fl.addWidget(self.fx_label)
        root.addWidget(fbar)

        # Body: Spreadsheet Grid + Chart/Pivot Panel
        body = QWidget()
        bl = QHBoxLayout(body)
        bl.setContentsMargins(20, 18, 20, 18)
        bl.setSpacing(20)

        self.table = QTableWidget(6, 7)
        self.table.setHorizontalHeaderLabels(["Region", "Segment", "Q1 ($K)", "Q2 ($K)", "Q3 ($K)", "Q4 ($K)", "Total ($K)"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setDefaultSectionSize(54)
        self.table.setStyleSheet(
            "QTableWidget { background: #ffffff; border: 1px solid #cbd5e1; border-radius: 10px; font-size: 13px; gridline-color: #e2e8f0; }"
            "QHeaderView::section { background: #f1f5f9; font-weight: bold; padding: 8px; border: 1px solid #e2e8f0; }"
        )
        self.populate_table(show_totals=False)
        bl.addWidget(self.table, stretch=3)

        self.chart = ChartCanvas()
        bl.addWidget(self.chart, stretch=2)
        root.addWidget(body, stretch=1)

        # Optional floating Folder Picker modal for Demo 3 (Work With Me)
        self.folder_modal = QFrame(self)
        self.folder_modal.setGeometry(440, 230, 480, 240)
        self.folder_modal.setStyleSheet(
            "background: #0f172a; color: #f8fafc; border: 2px solid #10b981; border-radius: 14px;"
        )
        ml = QVBoxLayout(self.folder_modal)
        ml.setContentsMargins(24, 20, 24, 20)
        m_title = QLabel("📁 Export Bar Chart Report — Select Destination")
        m_title.setStyleSheet("font-size: 15px; font-weight: bold; border: none;")
        m_list = QLabel("  ▸  C:\\Workspace\\Drafts\n  ▾  C:\\Clients\\Q4_Board_Deck   [Selected]\n  ▸  C:\\Users\\Archive")
        m_list.setStyleSheet("background: #1e293b; border-radius: 8px; padding: 12px; font-family: Consolas; font-size: 13px; border: none;")
        m_btn = QLabel("Confirm & Save PDF")
        m_btn.setAlignment(Qt.AlignmentFlag.AlignCenter)
        m_btn.setFixedHeight(38)
        m_btn.setStyleSheet("background: #10b981; color: #052e16; font-weight: bold; border-radius: 8px; border: none;")
        ml.addWidget(m_title)
        ml.addWidget(m_list)
        ml.addWidget(m_btn)
        self.folder_modal.hide()

    def populate_table(self, show_totals: bool) -> None:
        q_sums = [0, 0, 0, 0]
        grand = 0
        for r, (reg, seg, q1, q2, q3, q4) in enumerate(ROWS):
            tot = q1 + q2 + q3 + q4
            grand += tot
            for qi, qv in enumerate((q1, q2, q3, q4)):
                q_sums[qi] += qv
            vals = [reg, seg, f"${q1}K", f"${q2}K", f"${q3}K", f"${q4}K", f"${tot}K" if show_totals else "—"]
            for c, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                if c >= 2:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if c == 6 and show_totals:
                    it.setBackground(QColor("#e0f2fe"))
                    it.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
                self.table.setItem(r, c, it)

        sum_vals = ["TOTAL", "All Regions", *[f"${s}K" for s in q_sums], f"${grand}K" if show_totals else "—"]
        for c, txt in enumerate(sum_vals):
            it = QTableWidgetItem(txt if show_totals or c < 2 else "—")
            if c >= 2:
                it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it.setBackground(QColor("#dcfce7" if show_totals else "#f8fafc"))
            it.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
            self.table.setItem(5, c, it)


def render_composite(win: DataSheetWindow, overlay: SkydiveOverlay) -> str:
    """Render both the real PyQt6 Workbook AND the real Nano-Skydive SkydiveOverlay onto one 1360x740 PNG (base64)."""
    overlay._tick()
    canvas = QImage(1360, 740, QImage.Format.Format_ARGB32_Premultiplied)
    canvas.fill(0)
    win.render(canvas)
    painter = QPainter(canvas)
    overlay.render(painter, QPointF(0, 0).toPoint())
    painter.end()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tmp_p = OUT_DIR / "_tmp.png"
    canvas.save(str(tmp_p), "PNG")
    return base64.b64encode(tmp_p.read_bytes()).decode("ascii")


def capture_all_demo_states() -> None:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    win = DataSheetWindow()
    overlay = SkydiveOverlay(MonitorRect(0, 0, 1360, 740), exclude_from_capture=False)
    overlay.setFixedSize(1360, 740)

    dpr = float(overlay.devicePixelRatioF())

    def center_of(w: QWidget) -> tuple[int, int]:
        p = w.mapTo(win, w.rect().center())
        return round(p.x() * dpr), round(p.y() * dpr)

    # Force layout calculation
    win.show()
    app.processEvents()

    c_autosum = center_of(win.btn_autosum)
    c_line = center_of(win.btn_line)
    c_bar = center_of(win.btn_bar)
    c_pivot = center_of(win.btn_pivot)
    c_region = center_of(win.btn_region)
    c_export = center_of(win.btn_export)

    frames: dict[str, dict] = {}

    # --- DEMO 1: TALK & ACT ---
    overlay.push(OverlayEvent("clear", {}))
    overlay.push(OverlayEvent("state", {"state": AgentState.WATCHING, "reason": "Listening to user"}))
    win.populate_table(False)
    win.chart.mode = "empty"
    frames["d1_initial"] = {"img": render_composite(win, overlay), "cursor": [680, 380]}

    overlay.push(OverlayEvent("state", {"state": AgentState.ACTING, "reason": "AutoSum Q1-Q4"}))
    overlay.push(OverlayEvent("ripple", {"x": c_autosum[0], "y": c_autosum[1], "label": "AutoSum"}))
    overlay.push(OverlayEvent("toast", {"text": "Stream ACT: click('AutoSum Totals')"}))
    win.populate_table(True)
    win.fx_label.setText("fx   =SUM(C2:F6)  ->  Grand Total: $900K (+58.5% Q1->Q4)")
    frames["d1_autosum"] = {"img": render_composite(win, overlay), "cursor": [round(c_autosum[0] / dpr), round(c_autosum[1] / dpr)]}

    overlay.push(OverlayEvent("ripple", {"x": c_line[0], "y": c_line[1], "label": "Line Chart"}))
    overlay.push(OverlayEvent("toast", {"text": "Stream ACT: click('Insert Line Chart')"}))
    win.chart.mode = "line"
    win.chart.update()
    frames["d1_chart"] = {"img": render_composite(win, overlay), "cursor": [round(c_line[0] / dpr), round(c_line[1] / dpr)]}

    # --- DEMO 2: TEACH ME (Zero Mouse Takeover!) ---
    overlay.push(OverlayEvent("clear", {}))
    overlay.push(OverlayEvent("toast", {"text": "Mode: TEACH ME (Clicks blocked)"}))
    overlay.push(OverlayEvent("state", {"state": AgentState.GUIDING, "reason": "TEACH ME Mode"}))
    win.chart.mode = "empty"
    win.chart.update()
    g_piv = win.btn_pivot.geometry()
    p_piv = win.btn_pivot.mapTo(win, win.btn_pivot.rect().topLeft())
    overlay.push(OverlayEvent("box", {
        "x": round((p_piv.x() - 5) * dpr), "y": round((p_piv.y() - 5) * dpr),
        "w": round((g_piv.width() + 10) * dpr), "h": round((g_piv.height() + 10) * dpr),
        "label": "Step 1: Click PivotTable",
    }))
    frames["d2_step1"] = {"img": render_composite(win, overlay), "cursor": [920, 520]}

    overlay.push(OverlayEvent("pointer", {"x": c_region[0], "y": c_region[1], "label": "Step 2: Check Group by Region"}))
    win.chart.mode = "pivot"
    win.chart.update()
    frames["d2_step2"] = {"img": render_composite(win, overlay), "cursor": [920, 520]}

    # --- DEMO 3: INTERRUPT ANYTIME & WORK WITH ME ---
    overlay.push(OverlayEvent("clear", {}))
    win.chart.mode = "line"
    win.chart.update()
    overlay.push(OverlayEvent("state", {"state": AgentState.ACTING, "reason": "Exporting Line Chart PDF..."}))
    overlay.push(OverlayEvent("ripple", {"x": c_export[0], "y": c_export[1], "label": "Export Line PDF"}))
    frames["d3_old_plan"] = {"img": render_composite(win, overlay), "cursor": [round(c_export[0] / dpr), round(c_export[1] / dpr)]}

    # Instant Barge-In Flash!
    overlay.push(OverlayEvent("state", {"state": AgentState.WATCHING, "reason": "INTERRUPTED (<5ms) -> Redirecting"}))
    overlay.push(OverlayEvent("toast", {"text": "Barge-In: Cancelled old export -> Switching to Bar Chart"}))
    frames["d3_interrupted"] = {"img": render_composite(win, overlay), "cursor": [round(c_export[0] / dpr) - 60, round(c_export[1] / dpr) + 40]}

    # Pivoted to Bar Chart + Work-With-Me Folder Checkpoint!
    win.chart.mode = "bar"
    win.chart.update()
    win.folder_modal.show()
    app.processEvents()
    overlay.push(OverlayEvent("state", {"state": AgentState.GUIDING, "reason": "WORK WITH ME"}))
    overlay.push(OverlayEvent("ripple", {"x": c_bar[0], "y": c_bar[1], "label": "Bar Chart"}))
    overlay.push(OverlayEvent("pointer", {"x": round(680 * dpr), "y": round(430 * dpr), "label": "Your turn: Confirm Client Folder"}))
    frames["d3_collab"] = {"img": render_composite(win, overlay), "cursor": [round(c_bar[0] / dpr), round(c_bar[1] / dpr)]}

    win.close()
    overlay.close()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_json = OUT_DIR / "demo_frames.json"
    out_json.write_text(json.dumps(frames), encoding="utf-8")
    print(f"[RealDemos] Captured {len(frames)} native PyQt6 + SkydiveOverlay composite states -> {out_json}")


if __name__ == "__main__":
    capture_all_demo_states()

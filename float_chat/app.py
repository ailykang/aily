# -*- coding: utf-8 -*-
"""PySide6 Always-on-Top Multi-AI Floating Chat Room (AILY + Codex + Claude + AGY + SSH).

Features:
- Immediate execution on @mention (no approval card) with live streaming & elapsed timer
- Agent-to-agent meeting relay (e.g. Claude -> @codex -> @claude) visible live in the room
- Mode toggle: read-only (plan) vs work (edit/auto)
- Per-agent model selector & session manager (new / --last / custom session ID)
- Local PC or configured SSH host execution + @ssh direct command
"""
from datetime import date
import hashlib
import os
import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal, QTimer, QSize, QLockFile, QStandardPaths
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtGui import QAction, QColor, QFontMetrics, QGuiApplication, QTextOption, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSizePolicy,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

# Support both the standalone launch script and imports from the workspace.
WORKSPACE = str(Path(__file__).resolve().parents[1])
if WORKSPACE not in sys.path:
    sys.path.insert(0, WORKSPACE)

from aily_config import CONFIG
import computer_use as cu
import engine as eng
import delivery_status as delivery
import mobile_server as msrv
from room_tools import RoomTools, RoomToolError


DARK_QSS = """
QMainWindow, QDialog, QWidget#root {
    background-color: #0f172a;
    color: #e2e8f0;
    font-family: "Malgun Gothic", "Segoe UI", sans-serif;
    font-size: 13px;
}
QFrame#headerBar, QFrame#composerBar {
    background-color: #1e293b;
    border-radius: 10px;
    border: 1px solid #334155;
}
QScrollArea {
    background-color: #0f172a;
    border: none;
}
QWidget#chatContainer {
    background-color: #0f172a;
}
QTextEdit#inputBox, QLineEdit {
    background-color: #0f172a;
    color: #f8fafc;
    border: 1px solid #334155;
    border-radius: 8px;
    padding: 5px 8px;
    font-size: 13px;
}
QTextEdit#inputBox:focus, QLineEdit:focus {
    border: 1px solid #38bdf8;
}
QPushButton {
    background-color: #334155;
    color: #f1f5f9;
    border: 1px solid #475569;
    border-radius: 6px;
    padding: 3px 8px;
    font-weight: 600;
    font-size: 12px;
}
QPushButton:hover {
    background-color: #475569;
}
QPushButton#sendBtn {
    background-color: #2563eb;
    border-color: #3b82f6;
    color: #ffffff;
    padding: 6px 14px;
    font-size: 13px;
}
QPushButton#sendBtn:hover {
    background-color: #1d4ed8;
}
QPushButton#stopAllBtn, QPushButton#cancelBtn {
    background-color: #991b1b;
    border-color: #dc2626;
    color: #ffffff;
}
QPushButton#stopAllBtn:hover, QPushButton#cancelBtn:hover {
    background-color: #b91c1c;
}
QComboBox, QSpinBox {
    background-color: #0f172a;
    color: #e2e8f0;
    border: 1px solid #475569;
    border-radius: 6px;
    padding: 2px 6px;
    font-size: 12px;
}
QCheckBox {
    color: #cbd5e1;
    spacing: 4px;
    font-size: 12px;
}
QLabel {
    color: #e2e8f0;
}
QComboBox QAbstractItemView {
    background-color: #1e293b;
    color: #f1f5f9;
    selection-background-color: #2563eb;
    selection-color: #ffffff;
    border: 1px solid #475569;
}
QMenu {
    background-color: #1e293b;
    color: #f1f5f9;
    border: 1px solid #475569;
}
QMenu::item:selected {
    background-color: #2563eb;
}
QToolTip {
    background-color: #1e293b;
    color: #f8fafc;
    border: 1px solid #475569;
}
QMessageBox, QMessageBox QLabel, QDialog QLabel {
    background-color: #0f172a;
    color: #e2e8f0;
}
QLabel#dimLabel {
    color: #94a3b8;
    font-size: 11px;
}
"""


def _make_tray_icon():
    pm = QPixmap(32, 32)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor('#2563eb'))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(2, 2, 28, 28, 8, 8)
    p.setPen(QColor('#ffffff'))
    p.drawText(pm.rect(), Qt.AlignCenter, 'AI')
    p.end()
    return QIcon(pm)


def _unread_icon(count):
    if not count: return QIcon()
    pm=QPixmap(36,24); pm.fill(Qt.transparent)
    painter=QPainter(pm); painter.setRenderHint(QPainter.Antialiasing)
    painter.setBrush(QColor('#d92d3f')); painter.setPen(Qt.NoPen)
    label=str(count) if count<=99 else '99+'
    width=24 if count<10 else 34
    painter.drawRoundedRect(0,1,width,22,11,11)
    painter.setPen(QColor('#ffffff')); font=painter.font();font.setBold(True);font.setPixelSize(13);painter.setFont(font)
    painter.drawText(0,1,width,22,Qt.AlignCenter,label);painter.end()
    return QIcon(pm)


class AilyWorker(QThread):
    chunk_ready = Signal(str, str)       # msg_id, text
    finished_reply = Signal(str, dict)   # msg_id, result

    def __init__(self, chat_engine, room_id, msg_id, prompt, model, include_history, workdir, space, user_requested,
                 meeting_context=None, restricted=False):
        super().__init__()
        self.chat_engine = chat_engine
        self.room_id = room_id
        self.msg_id = msg_id
        self.prompt = prompt
        self.model = model
        self.include_history = include_history
        self.workdir = workdir
        self.space = space
        self.user_requested = user_requested
        self.meeting_context = meeting_context
        self.restricted = restricted

    def run(self):
        res = self.chat_engine.run_aily(
            self.room_id,
            self.prompt,
            model=self.model,
            include_history=self.include_history,
            on_chunk=lambda txt: self.chunk_ready.emit(self.msg_id, txt),
            msg_id=self.msg_id,
            workdir=self.workdir,
            space=self.space,
            user_requested=self.user_requested,
            meeting_context=self.meeting_context,
            restricted=self.restricted,
        )
        self.finished_reply.emit(self.msg_id, res)


class DirectCliWorker(QThread):
    chunk_ready = Signal(str, str)       # msg_id, text
    status_note = Signal(str, str)       # msg_id, note
    finished_reply = Signal(str, dict)   # msg_id, result

    def __init__(self, chat_engine, room_id, msg_id, provider, workdir, prompt,
                 include_history, use_session, mode, model, ssh_host, remote_workdir, image_path=None, requested_by=None):
        super().__init__()
        self.chat_engine = chat_engine
        self.room_id = room_id
        self.msg_id = msg_id
        self.provider = provider
        self.workdir = workdir
        self.prompt = prompt
        self.include_history = include_history
        self.use_session = use_session
        self.mode = mode
        self.model = model
        self.ssh_host = ssh_host
        self.remote_workdir = remote_workdir
        self.image_path = image_path
        self.requested_by = requested_by

    def run(self):
        res = self.chat_engine.run_cli_direct(
            self.room_id,
            self.msg_id,
            self.provider,
            self.workdir,
            self.prompt,
            include_history=self.include_history,
            use_session=self.use_session,
            mode=self.mode,
            model=self.model,
            ssh_host=self.ssh_host,
            remote_workdir=self.remote_workdir,
            image_path=self.image_path,
            requested_by=self.requested_by,
            on_chunk=lambda txt: self.chunk_ready.emit(self.msg_id, txt),
            on_status=lambda note: self.status_note.emit(self.msg_id, note),
        )
        self.finished_reply.emit(self.msg_id, res)


class ComputerUseWorker(QThread):
    """Autonomous multi-step Windows Computer Use loop (max 10 steps, ESC / corner / stop button abort)."""
    capture_needed = Signal(object, object)  # (result_dict, done_event)
    chunk_ready = Signal(str, str)
    status_note = Signal(str, str)
    finished_reply = Signal(str, dict)

    def __init__(self, chat_engine, room_id, msg_id, goal, workdir, driver, model, stop_event, max_steps=cu.MAX_CU_STEPS):
        super().__init__()
        self.chat_engine = chat_engine
        self.room_id = room_id
        self.msg_id = msg_id
        self.goal = goal
        self.workdir = workdir
        self.driver = driver if driver in eng.CLI_PROVIDERS else 'codex'
        self.model = model
        self.stop_event = stop_event
        self.max_steps = max(1, min(cu.MAX_CU_STEPS, int(max_steps)))

    def _sleep_interruptible(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            reason = cu.check_emergency_stop(self.stop_event)
            if reason:
                return reason
            time.sleep(0.1)
        return None

    def run(self):
        if not CONFIG['enable_computer_use']:
            self.finished_reply.emit(self.msg_id, {
                'provider': 'cu', 'status': 'failed', 'output': 'Computer Use 설정 안 됨', 'elapsed': 0.0,
            })
            return
        t0 = time.monotonic()
        logs = [f'🖱️ Computer Use 시작 ({eng.PROVIDER_LABELS.get(self.driver, self.driver)}, 최대 {self.max_steps}스텝 · ESC/좌상단 모서리로 즉시 중단)']
        self.chunk_ready.emit(self.msg_id, '\n'.join(logs))
        history_lines = []
        final_status = 'done'

        for step in range(1, self.max_steps + 1):
            abort_reason = cu.check_emergency_stop(self.stop_event)
            if abort_reason:
                logs.append(f'🛑 [중단] {abort_reason}')
                final_status = 'failed'
                break

            active_title = cu.get_foreground_window_title()
            sens = cu.check_sensitive_window(active_title)
            if sens:
                logs.append(f'🛡️ [안전 차단] 민감 창("{active_title}", 키워드: {sens})이 감지되어 자동 조작을 즉시 중단했습니다.')
                final_status = 'failed'
                break

            self.status_note.emit(self.msg_id, f'스텝 {step}/{self.max_steps}: 화면 캡처 중...')
            cap_res = {}
            cap_ev = threading.Event()
            self.capture_needed.emit(cap_res, cap_ev)
            if not cap_ev.wait(timeout=8.0) or not cap_res.get('path'):
                logs.append(f'❌ [스텝 {step}] 화면 캡처 실패: {cap_res.get("error", "시간 초과")}')
                final_status = 'failed'
                break

            png_path = cap_res['path']
            sw, sh = cu.get_screen_size()
            self.status_note.emit(self.msg_id, f'스텝 {step}/{self.max_steps}: {eng.PROVIDER_LABELS[self.driver]} 화면 분석 중...')

            step_prompt = cu.build_cu_step_prompt(
                self.goal, step, self.max_steps, png_path, sw, sh, active_title, history_lines
            )
            res = self.chat_engine.run_cli_direct(
                self.room_id,
                f'{self.msg_id}_s{step}',
                self.driver,
                self.workdir,
                step_prompt,
                include_history=False,
                use_session=False,
                mode='read-only',
                model=self.model,
                image_path=png_path,
                requested_by='cu',
            )
            abort_reason = cu.check_emergency_stop(self.stop_event)
            if abort_reason:
                logs.append(f'🛑 [중단] {abort_reason}')
                final_status = 'failed'
                break

            if res.get('status') != 'done':
                logs.append(f'❌ [스텝 {step}] AI 판단 실패:\n{(res.get("output") or "")[:300]}')
                final_status = 'failed'
                break

            act = cu.parse_cu_action(res.get('output') or '')
            if not act:
                logs.append(f'❌ [스텝 {step}] 액션 JSON 파싱 실패:\n{(res.get("output") or "")[:240]}')
                final_status = 'failed'
                break

            thought = str(act.get('thought') or '').strip()
            kind = act['action']

            if kind in ('done', 'abort'):
                summary = cu.execute_cu_action(act, dry_run=True)
                logs.append(f'{"✅" if kind == "done" else "⚠️"} [스텝 {step}/{self.max_steps}] {summary}')
                final_status = 'done' if kind == 'done' else 'failed'
                self.chunk_ready.emit(self.msg_id, '\n'.join(logs))
                break

            # Re-check sensitive window right before physical input
            sens2 = cu.check_sensitive_window()
            if sens2:
                logs.append(f'🛡️ [안전 차단] 실행 직전 민감 창({sens2}) 감지로 중단했습니다.')
                final_status = 'failed'
                break

            self.status_note.emit(self.msg_id, f'스텝 {step}/{self.max_steps}: 액션 실행 중...')
            try:
                desc = cu.execute_cu_action(act, dry_run=False)
            except Exception as exc:
                logs.append(f'❌ [스텝 {step}] 실행 오류: {exc}')
                final_status = 'failed'
                break

            line = f'• [스텝 {step}/{self.max_steps}] {desc}' + (f' — {thought[:80]}' if thought else '')
            logs.append(line)
            history_lines.append(line)
            self.chunk_ready.emit(self.msg_id, '\n'.join(logs))

            abort_reason = self._sleep_interruptible(0.7)
            if abort_reason:
                logs.append(f'🛑 [중단] {abort_reason}')
                final_status = 'failed'
                break
        else:
            logs.append(f'⏱️ 최대 {self.max_steps}스텝에 도달해 안전 종료했습니다.')

        self.finished_reply.emit(self.msg_id, {
            'provider': 'cu',
            'status': final_status,
            'output': '\n'.join(logs),
            'elapsed': round(time.monotonic() - t0, 2),
        })


class SshWorker(QThread):
    chunk_ready = Signal(str, str)
    finished_reply = Signal(str, dict)

    def __init__(self, chat_engine, msg_id, host, remote_cmd):
        super().__init__()
        self.chat_engine = chat_engine
        self.msg_id = msg_id
        self.host = host
        self.remote_cmd = remote_cmd

    def run(self):
        res = self.chat_engine.run_ssh_command(
            self.msg_id,
            self.host,
            self.remote_cmd,
            on_chunk=lambda txt: self.chunk_ready.emit(self.msg_id, txt),
        )
        self.finished_reply.emit(self.msg_id, res)


class ComposerTextEdit(QTextEdit):
    submit_requested = Signal()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._composing = False

    def inputMethodEvent(self, event):
        self._composing = bool(event.preeditString())
        super().inputMethodEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not (event.modifiers() & Qt.ShiftModifier):
            if self._composing:
                super().keyPressEvent(event)
                return
            if not event.isAutoRepeat():
                self.submit_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class BubbleText(QTextBrowser):
    """Message body that wraps anywhere (long paths too) and sizes itself like a messenger bubble."""

    def __init__(self, text=''):
        super().__init__()
        self.setFrameShape(QFrame.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setOpenLinks(False)
        self.document().setDocumentMargin(0)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setMinimumWidth(40)
        self.setStyleSheet('QTextBrowser { background: transparent; color: #f8fafc; font-size: 13px; border: none; }')
        self.setText(text)

    def setText(self, text):
        self.setPlainText(text)
        self.updateGeometry()
        self._fit()

    def text(self):
        return self.toPlainText()

    def sizeHint(self):
        # Short messages hug their text; long ones ask for a wide bubble and the row caps them.
        fm = QFontMetrics(self.font())
        w = max((fm.horizontalAdvance(ln) for ln in self.toPlainText().splitlines() or ['']), default=0) + 6
        return QSize(min(w, 2000), self.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        self.document().setTextWidth(self.viewport().width())
        h = int(self.document().size().height()) + 2
        if h != self.height():
            self.setFixedHeight(h)


def usage_token_suffix(usage):
    counts = (usage.get('input_tokens'), usage.get('output_tokens'))
    if None in counts:
        return ''
    total = sum(counts)
    text = f'{total / 1000:.1f}k' if total >= 1000 else str(total)
    return f' · {text} 토큰'


class MessageBubble(QFrame):
    cancel_requested = Signal(str)    # msg_id
    remember_requested = Signal(str)  # text
    session_requested = Signal(str, str, bool)  # msg_id, sender, running

    def __init__(self, msg_id, sender, text, ts=None, status='done', subtitle='', parent=None, role=None, meta=None):
        super().__init__(parent)
        self.msg_id = msg_id
        self.sender = sender
        self._start_t = time.monotonic()
        self._running = status in ('running', 'streaming')

        is_user = sender == 'user'
        color = eng.PROVIDER_COLORS.get(sender, '#64748b')
        bg = '#1d4ed8' if is_user else ('#162032' if sender == 'system' else '#1e293b')
        border = '#3b82f6' if is_user else color

        self.setStyleSheet(
            f'QFrame {{ background-color: {bg}; border: 1px solid {border}; border-radius: 10px; }}'
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 7, 10, 7)
        lay.setSpacing(4)

        top = QHBoxLayout()
        who = '나' if is_user else eng.PROVIDER_LABELS.get(sender, sender)
        if subtitle:
            who = f'{who} · {subtitle}'
        name_lbl = QLabel(who)
        name_lbl.setStyleSheet(f'color: {"#dbeafe" if is_user else color}; font-weight: 700; font-size: 12px; border: none;')
        top.addWidget(name_lbl)
        top.addStretch(1)

        t_str = time.strftime('%H:%M', time.localtime(ts or time.time()))
        state=delivery.message_display(status,role,sender,meta)
        self.meta_lbl = QLabel(f'{t_str} · {state["label"]}' if not self._running else f'{t_str} · 실행 중 · 0s')
        self.meta_lbl.setToolTip(state['next_step'])
        self.meta_lbl.setWordWrap(True)
        self.meta_lbl.setStyleSheet('color: #94a3b8; font-size: 11px; border: none;')
        top.addWidget(self.meta_lbl)

        self.remember_btn = QPushButton('💾')
        self.remember_btn.setToolTip('확정한 사실·규칙을 직접 적어 AILY 기억에 저장')
        self.remember_btn.setFixedWidth(28)
        self.remember_btn.setVisible(not self._running and sender != 'system')
        self.remember_btn.clicked.connect(lambda: self.remember_requested.emit(self.body_lbl.text()))
        top.addWidget(self.remember_btn)

        self.session_btn = QPushButton('세션에서 보기')
        self.session_btn.setToolTip('작업 중이면 진행 내용을 읽기 전용으로, 끝났으면 그 세션을 터미널에서 이어 엽니다')
        self.session_btn.setVisible(sender in ('claude', 'codex', 'agy'))
        self.session_btn.clicked.connect(lambda: self.session_requested.emit(self.msg_id, self.sender, self._running))
        top.addWidget(self.session_btn)

        self.cancel_btn = QPushButton('■ 중지')
        self.cancel_btn.setObjectName('cancelBtn')
        self.cancel_btn.setVisible(self._running and sender in eng.ALL_TARGETS)
        self.cancel_btn.clicked.connect(lambda: self.cancel_requested.emit(self.msg_id))
        top.addWidget(self.cancel_btn)
        lay.addLayout(top)

        self.status_lbl = QLabel('')
        self.status_lbl.setVisible(False)
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet('color: #94a3b8; font-size: 11px; font-style: italic; border: none;')
        lay.addWidget(self.status_lbl)
        if state['state'] in ('failed','queued','unknown'):
            self.set_status_note(state['next_step'])

        self.body_lbl = BubbleText(text)
        lay.addWidget(self.body_lbl)

        self._timer = None
        if self._running:
            self._timer = QTimer(self)
            self._timer.timeout.connect(self._tick)
            self._timer.start(1000)

    def _tick(self):
        sec = int(time.monotonic() - self._start_t)
        self.meta_lbl.setText(f'실행 중 · {sec}s')
        if sec > 0 and sec % 30 == 0 and not self.status_lbl.isVisible():
            self.set_status_note(f'⏳ 중간 보고 ({sec}초 경과) — 응답 생성/작업 계속 진행 중...')

    def set_status_note(self, note):
        if note:
            self.status_lbl.setText(f'▸ {note}')
            self.status_lbl.setVisible(True)

    def set_text(self, text, meta_suffix=None, finished=False, terminal_status=None):
        self.body_lbl.setText(text)
        if meta_suffix is not None:
            self.meta_lbl.setText(meta_suffix)
        if finished:
            if terminal_status:self.meta_lbl.setToolTip(delivery.message_display(terminal_status,'assistant',self.sender)['next_step'])
            self._running = False
            if self._timer:
                self._timer.stop()
            self.cancel_btn.setVisible(False)
            self.status_lbl.setVisible(False)
            if self.sender != 'system':
                self.remember_btn.setVisible(True)


class RememberDialog(QDialog):
    def __init__(self, chat_engine, room_id, default_space='hq', parent=None):
        super().__init__(parent)
        self.engine = chat_engine
        self.room_id = room_id
        self.setWindowTitle('AILY 확정 기억 저장')
        self.resize(440, 290)
        self.setStyleSheet(DARK_QSS)

        lay = QVBoxLayout(self)
        form = QFormLayout()

        self.space_cb = QComboBox()
        self.space_cb.addItem('업무 기억', 'hq')
        self.space_cb.addItem('개인 (분리 보관 · 개인/재무/법률)', 'personal')
        self.space_cb.setCurrentIndex(1 if default_space == 'personal' else 0)
        form.addRow('저장 공간', self.space_cb)

        lay.addLayout(form)

        self.text_edit = QTextEdit()
        self.text_edit.setPlaceholderText('확정한 사실이나 규칙을 직접 적어 주세요. 최대 500자')
        lay.addWidget(self.text_edit, 1)
        self.confirm_chk = QCheckBox('이 내용이 확정된 사실 또는 규칙임을 확인했습니다.')
        lay.addWidget(self.confirm_chk)

        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        save = btns.button(QDialogButtonBox.Save)
        def update_save():
            save.setEnabled(self.confirm_chk.isChecked() and 0 < len(self.text_edit.toPlainText().strip()) <= 500)
        self.confirm_chk.toggled.connect(update_save)
        self.text_edit.textChanged.connect(update_save)
        update_save()
        btns.accepted.connect(self._save)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _save(self):
        txt = self.text_edit.toPlainText().strip()
        if not self.confirm_chk.isChecked() or not 0 < len(txt) <= 500:
            return
        res = self.engine.remember_to_aily(
            txt,
            space=self.space_cb.currentData() or 'hq',
            source=f'float_chat:{self.room_id}',
            confirmed=True,
        )
        if res.get('ok'):
            QMessageBox.information(self, '기억 저장 완료', f"저장한 기억을 확인했습니다. 기록 번호 {res['id']}.")
            self.accept()
        else:
            QMessageBox.warning(self, '기억 저장 실패', str(res.get('error') or '저장에 실패했습니다.'))


class ModelSettingsDialog(QDialog):
    def __init__(self, chat_engine, room_id, parent=None):
        super().__init__(parent)
        self.engine = chat_engine
        self.room_id = room_id
        self.setWindowTitle('⚙️ 에이전트별 모델 설정')
        self.resize(390, 240)
        self.setStyleSheet(DARK_QSS)

        lay = QVBoxLayout(self)
        form = QFormLayout()
        cur = self.engine.get_agent_models(room_id)
        self.combos = {}
        self.pc = {}

        for p in eng.PROVIDERS:
            cb = QComboBox()
            if p == 'aily':
                # The PC llama-server answers every AILY request while it is up, so the Mac size choice would do nothing.
                self.pc = eng.aily_pc_model(timeout=3)
                if self.pc.get('up'):
                    for f, lbl in self.pc.get('models', []):
                        cb.addItem(f'{lbl} · PC', f)
                    idx = cb.findData(self.pc.get('file'))
                    cb.setCurrentIndex(max(idx, 0))
                else:
                    for k, lbl in eng.AILY_MODELS.items():
                        cb.addItem(f'{k} — {lbl} · Mac', k)
                    idx = cb.findData(cur.get('aily', 'normal'))
                    cb.setCurrentIndex(idx if idx >= 0 else 1)
            else:
                cb.setEditable(True)
                presets = eng.AGENT_MODEL_PRESETS.get(p, [''])
                for item in presets:
                    cb.addItem(item if item else '(CLI 기본값)', item)
                val = cur.get(p, '')
                if val:
                    idx = cb.findData(val)
                    if idx >= 0:
                        cb.setCurrentIndex(idx)
                    else:
                        cb.setEditText(val)
            form.addRow(eng.PROVIDER_LABELS[p], cb)
            self.combos[p] = cb

        self.cu_driver_cb = QComboBox()
        for p in eng.CLI_PROVIDERS:
            self.cu_driver_cb.addItem(eng.PROVIDER_LABELS[p], p)
        cur_cu = self.engine.get_setting(room_id, 'cu_driver', 'codex')
        c_idx = self.cu_driver_cb.findData(cur_cu)
        self.cu_driver_cb.setCurrentIndex(c_idx if c_idx >= 0 else 0)
        form.addRow('🖱️ Computer Use 담당', self.cu_driver_cb)

        self.report_driver_cb = QComboBox()
        for p in eng.PROVIDERS:
            self.report_driver_cb.addItem(eng.PROVIDER_LABELS[p], p)
        cur_rep = self.engine.get_setting(room_id, 'report_driver', 'aily')
        r_idx = self.report_driver_cb.findData(cur_rep)
        self.report_driver_cb.setCurrentIndex(r_idx if r_idx >= 0 else 0)
        form.addRow('📋 자동 중간보고 담당', self.report_driver_cb)

        lay.addLayout(form)
        hint = QLabel('※ Codex / Claude / AGY는 비워두면 CLI 기본 모델 사용. 원하는 모델명을 직접 입력할 수도 있습니다.')
        hint.setWordWrap(True)
        hint.setObjectName('dimLabel')
        lay.addWidget(hint)

        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btns.accepted.connect(self._save)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _save(self):
        for p, cb in self.combos.items():
            if p == 'aily' and self.pc.get('up'):
                f = cb.currentData()
                if f and f != self.pc.get('file'):
                    r = eng.aily_pc_model(f)
                    if r.get('error'):
                        QMessageBox.warning(self, 'AILY 모델', f"바꾸지 못했습니다: {r['error']}")
                        return
                    QMessageBox.information(self, 'AILY 모델', f"{r.get('switching', f)}(으)로 바꾸는 중입니다. 1~3분 동안은 AILY가 답하지 못합니다.")
                continue
            if p == 'aily':
                val = cb.currentData() or 'normal'
            else:
                txt = cb.currentText().strip()
                val = '' if txt in ('', '(CLI 기본값)') else txt
            self.engine.set_agent_model(self.room_id, p, val)
        self.engine.set_setting(self.room_id, 'cu_driver', self.cu_driver_cb.currentData() or 'codex')
        self.engine.set_setting(self.room_id, 'report_driver', self.report_driver_cb.currentData() or 'aily')
        self.accept()


class MobileLinkDialog(QDialog):
    def __init__(self, mobile_srv, parent=None):
        super().__init__(parent)
        self.setWindowTitle('📱 핸드폰 모바일 톡방 접속')
        self.resize(470, 210)
        self.setStyleSheet(DARK_QSS)

        lay = QVBoxLayout(self)
        if mobile_srv and mobile_srv._httpd is not None:
            info = QLabel(
                f'로컬 주소({mobile_srv.host}:{mobile_srv.port})에서 실행 중입니다.'
            )
            info.setWordWrap(True)
            lay.addWidget(info)

            url_box = QLineEdit(mobile_srv.url)
            url_box.setReadOnly(True)
            lay.addWidget(url_box)

            btn_row = QHBoxLayout()
            copy_btn = QPushButton('📋 접속 주소 복사')
            copy_btn.clicked.connect(lambda: self._copy(mobile_srv.url))
            btn_row.addWidget(copy_btn)
            close_btn = QPushButton('닫기')
            close_btn.clicked.connect(self.accept)
            btn_row.addWidget(close_btn)
            lay.addLayout(btn_row)
            otp=QPushButton('OTP 등록 확인 / 분실 복구')
            otp.clicked.connect(lambda:self._otp(mobile_srv))
            lay.addWidget(otp)
        else:
            err = QLabel('모바일 웹 서버 설정 또는 포트 8770 상태를 확인하세요.')
            err.setWordWrap(True)
            lay.addWidget(err)
            close_btn = QPushButton('닫기')
            close_btn.clicked.connect(self.accept)
            lay.addWidget(close_btn)

    def _otp(self,srv):
        try:
            if srv.owner_totp.enabled():
                if QMessageBox.question(self,'OTP 복구','이 Windows 계정에서 OTP를 해제하고 인증 세션을 모두 종료할까요?')==QMessageBox.Yes:
                    srv.owner_totp.native_reset()
                    QMessageBox.information(self,'OTP','해제되었습니다. 브라우저를 새로고침하세요.')
            else:
                if QMessageBox.question(self,'OTP 등록','브라우저 등록에 사용할 일회용 확인 코드를 발급할까요?')==QMessageBox.Yes:
                    ticket=srv.owner_totp.native_ticket()
                    QMessageBox.information(self,'OTP 등록 확인 코드',ticket+'\n5분 이내 브라우저 OTP 설정에 입력하세요.')
        except Exception:QMessageBox.warning(self,'OTP','보호 저장소를 확인할 수 없습니다. OTP 설정을 변경하지 않았습니다.')

    def _copy(self, text):
        QApplication.clipboard().setText(text)
        QMessageBox.information(self, '복사 완료', '모바일 접속 주소를 복사했습니다. 스마트폰 브라우저에 붙여넣어 북마크해 두세요.')


class SessionManagerDialog(QDialog):
    def __init__(self, chat_engine, room_id, ssh_host=None, parent=None):
        super().__init__(parent)
        self.engine = chat_engine
        self.room_id = room_id
        self.ssh_host = ssh_host
        self.setWindowTitle(f'🔗 세션 관리 ({ssh_host or "로컬 PC"})')
        self.resize(620, 280)
        self.setStyleSheet(DARK_QSS)

        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.edits = {}

        for p in eng.CLI_PROVIDERS:
            key = f'{p}@{ssh_host}' if ssh_host else p
            api_mode = self.engine.get_auth_modes(room_id).get(p)=='api'
            if api_mode:key += ':api'
            cur_sid = self.engine.get_session_id(room_id, key) or ''
            row = QHBoxLayout()
            # Editable list: pick a recent local session (time · folder · first request) or paste an ID.
            le = QComboBox()
            le.setEditable(True)
            le.setInsertPolicy(QComboBox.NoInsert)
            le.setMinimumWidth(260)
            le.addItem('(새 세션)', '')
            for sid, label in ([] if ssh_host or api_mode else eng.recent_cli_sessions(p)):
                le.addItem(label, sid)
                le.setItemData(le.count() - 1, sid, Qt.ToolTipRole)
            i = le.findData(cur_sid)
            if i >= 0:
                le.setCurrentIndex(i)
            else:
                le.setEditText(cur_sid)
            le.lineEdit().setPlaceholderText('비우면 새 세션 / 목록에서 고르거나 세션 ID 붙여넣기')
            btn_last = QPushButton('최근(--last)')
            btn_last.clicked.connect(lambda _=False, e=le: e.setEditText(eng.SESSION_LAST))
            btn_last.setEnabled(not api_mode)
            le.setEditable(not api_mode or bool(cur_sid))
            btn_new = QPushButton('새 세션')
            btn_new.clicked.connect(lambda _=False, e=le: e.setCurrentIndex(0))
            row.addWidget(le, 1)
            row.addWidget(btn_last)
            row.addWidget(btn_new)
            form.addRow(eng.PROVIDER_LABELS[p]+(' · API' if api_mode else ''), row)
            self.edits[key] = le

        lay.addLayout(form)
        hint = QLabel('※ 첫 호출 후 CLI가 반환하는 세션 ID가 자동 저장되어 이어집니다. 기존 터미널/앱 세션을 이어가려면 [최근(--last)]를 누르거나 세션 ID를 붙여넣으세요.')
        hint.setWordWrap(True)
        hint.setObjectName('dimLabel')
        lay.addWidget(hint)

        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btns.accepted.connect(self._save)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _save(self):
        for key, le in self.edits.items():
            txt = le.currentText().strip()
            # A picked list row shows its label; save the session ID behind it.
            sid = le.currentData() if le.currentIndex() >= 0 and txt == le.itemText(le.currentIndex()) else txt
            self.engine.set_session_id(self.room_id, key, (sid or '').strip())
        self.accept()


class FloatingChatWindow(QMainWindow):
    def __init__(self, chat_engine=None):
        super().__init__()
        self.engine = chat_engine or eng.FloatChatEngine()
        rooms = self.engine.get_rooms()
        self.room = next((r for r in rooms if r['id'] == 'main'), rooms[0])
        self.room_id = self.room['id']
        self.workdir = self.room['workdir']

        self._bubbles = {}          # msg_id -> MessageBubble
        self._closing = False
        self._restart_requested = False
        self._workers = {}          # msg_id -> QThread
        self._worker_rooms = {}     # msg_id -> room_id
        self._coalescer = eng.TargetCoalescer()
        self._last_stale_sweep = 0.0
        self._relay_counts = {}
        self._relay_allowed = {}     # msg_id -> owner-enabled initial relay consent
        self._meeting_replies = set()
        self._relay_return_to = {}  # ssh msg_id -> caller provider (auto-return SSH output!)
        self._aily_tasks = {}       # CLI msg_id -> task AILY handed off (its result becomes a Skill)
        self._relay_stopped_rooms = set()
        self._cu_stop_events = {}   # room_id -> threading.Event
        self._seen_msg_ids = set()
        self._attached_image = None
        self._cu_stop_event = threading.Event()
        self._cu_stop_events[self.room_id] = self._cu_stop_event
        self.mobile_server = None

        self.setWindowTitle('멀티 AI 플로팅 톡방 · AILY / Codex / Claude / AGY / SSH')
        self.resize(540, 770)
        self.setMinimumSize(420, 520)
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self.setStyleSheet(DARK_QSS)

        self._build_ui()
        self._build_tray()
        self._start_mobile_server()
        self._refresh_provider_badges()
        for room in self.engine.get_rooms():
            self.engine.cleanup_stale_running(
                room['id'], max_age_seconds=0, active_ids=(),
                note='[앱 재시작으로 이전 실행 상태 정리됨]',
            )
        self._load_history()

        # Poll SQLite every 1.5s for external session logs + mobile commands
        self._sync_timer = QTimer(self)
        self._sync_timer.timeout.connect(self._poll_external_messages)
        self._sync_timer.start(1500)

        # Proactive periodic interim report timer
        self._report_timer = QTimer(self)
        self._report_timer.timeout.connect(lambda: self._run_proactive_checkin(manual=False))
        self._apply_auto_report_interval()

        QShortcut(QKeySequence('Ctrl+K'), self, activated=self.input_box.setFocus)

    def _build_ui(self):
        root = QWidget(self)
        root.setObjectName('root')
        self.setCentralWidget(root)
        main_lay = QVBoxLayout(root)
        main_lay.setContentsMargins(8, 8, 8, 8)
        main_lay.setSpacing(6)

        # --- Header bar ---
        header = QFrame()
        header.setObjectName('headerBar')
        h_outer = QVBoxLayout(header)
        h_outer.setContentsMargins(10, 8, 10, 8)
        h_outer.setSpacing(6)

        row1 = QHBoxLayout()
        title = QLabel('💬 멀티 AI 플로팅 톡방')
        self._title_lbl = title
        title.setStyleSheet('font-size: 14px; font-weight: 700; color: #f8fafc;')
        row1.addWidget(title)
        row1.addStretch(1)

        self.stop_all_btn = QPushButton('■ 이 방 중지')
        self.stop_all_btn.setObjectName('stopAllBtn')
        self.stop_all_btn.setToolTip('지금 보고 있는 방의 AI/SSH 프로세스와 회의 릴레이만 중지')
        self.stop_all_btn.clicked.connect(self._stop_all)
        row1.addWidget(self.stop_all_btn)

        self.pin_btn = QPushButton('📌 고정')
        self.pin_btn.setCheckable(True)
        self.pin_btn.setChecked(True)
        self.pin_btn.clicked.connect(self._toggle_pin)
        row1.addWidget(self.pin_btn)

        self.opacity_slider = QSlider(Qt.Horizontal)
        self.opacity_slider.setRange(55, 100)
        self.opacity_slider.setValue(96)
        self.opacity_slider.setFixedWidth(56)
        self.opacity_slider.setToolTip('창 투명도')
        self.opacity_slider.valueChanged.connect(lambda v: self.setWindowOpacity(v / 100.0))
        row1.addWidget(self.opacity_slider)

        clear_btn = QPushButton('🧹')
        clear_btn.setToolTip('현재 톡방 대화 비우기')
        clear_btn.clicked.connect(self._clear_chat)
        row1.addWidget(clear_btn)

        restart_btn = QPushButton('🔄')
        restart_btn.setToolTip('톡방 재시작 (수정된 코드 즉시 반영)')
        restart_btn.clicked.connect(self._restart_app)
        row1.addWidget(restart_btn)

        usage_btn = QPushButton('📊')
        usage_btn.setToolTip('AI별 사용량 보기')
        usage_btn.setAccessibleName('AI별 사용량 보기')
        usage_btn.clicked.connect(self._open_usage_dialog)
        row1.addWidget(usage_btn)

        mobile_btn = QPushButton('📱')
        mobile_btn.setToolTip('모바일 웹 서버의 로컬 접속 주소 보기')
        mobile_btn.setEnabled(CONFIG['enable_mobile'])
        mobile_btn.clicked.connect(self._open_mobile_dialog)
        row1.addWidget(mobile_btn)
        h_outer.addLayout(row1)

        room_row = QHBoxLayout()
        room_row.setSpacing(6)
        room_lbl = QLabel('방')
        room_lbl.setObjectName('dimLabel')
        room_row.addWidget(room_lbl)
        self.room_cb = QComboBox()
        self.room_cb.setMinimumWidth(160)
        self.room_cb.setToolTip('업무방 선택. 다른 방에서 진행 중인 작업은 그대로 유지됩니다.')
        self.room_cb.currentIndexChanged.connect(self._on_room_changed)
        room_row.addWidget(self.room_cb, 1)
        self.add_room_btn = QPushButton('＋ 방')
        self.add_room_btn.setToolTip('새 업무방 추가')
        self.add_room_btn.clicked.connect(self._add_room_dialog)
        room_row.addWidget(self.add_room_btn)
        self.room_meta_lbl = QLabel('')
        self.room_meta_lbl.setObjectName('dimLabel')
        self.room_meta_lbl.setWordWrap(True)
        room_row.addWidget(self.room_meta_lbl, 2)
        h_outer.addLayout(room_row)
        self._refresh_room_combo()

        # Row 2: Quick mention pills (including @ssh and @all)
        row2 = QHBoxLayout()
        row2.setSpacing(4)
        self.badge_btns = {}
        for p in eng.ALL_TARGETS:
            btn = QPushButton(f'● @{p}')
            btn.setEnabled((p != 'ssh' or bool(eng.list_ssh_hosts())) and (p != 'cu' or CONFIG['enable_computer_use']))
            btn.clicked.connect(lambda checked=False, name=p: self._insert_mention(name))
            row2.addWidget(btn)
            self.badge_btns[p] = btn
        all_btn = QPushButton('@all'); self.all_members_btn=all_btn
        all_btn.setToolTip('현재 방에서 선택되고 설치가 확인된 에이전트만 호출')
        all_btn.clicked.connect(lambda: self._insert_mention('all'))
        row2.addWidget(all_btn)
        room_pin=QPushButton('방📌');room_pin.setToolTip('현재 방 상단 고정/해제');room_pin.clicked.connect(self._toggle_room_pinned);row2.addWidget(room_pin)
        archive_btn=QPushButton('방 보관');archive_btn.clicked.connect(self._archive_rooms_dialog);row2.addWidget(archive_btn)
        member_btn=QPushButton('구성원');member_btn.clicked.connect(self._native_members);row2.addWidget(member_btn)
        h_outer.addLayout(row2)

        # Row 3: Execution target (Local vs SSH), Mode (read-only vs work), Models, Sessions
        row3 = QHBoxLayout()
        row3.setSpacing(5)

        self.target_cb = QComboBox()
        self.target_cb.addItem('💻 로컬 PC', '')
        for host in eng.list_ssh_hosts():
            self.target_cb.addItem(f'🌐 SSH: {host}', host)
        saved_ssh = self.engine.get_setting(self.room_id, 'ssh_target', '')
        t_idx = self.target_cb.findData(saved_ssh)
        if t_idx >= 0:
            self.target_cb.setCurrentIndex(t_idx)
        self.target_cb.currentIndexChanged.connect(
            lambda: self.engine.set_setting(self.room_id, 'ssh_target', self.target_cb.currentData() or '')
        )
        self.target_cb.setToolTip('CLI 실행 위치 (로컬 PC 또는 설정한 SSH 원격 PC)')
        row3.addWidget(self.target_cb)

        self.mode_cb = QComboBox()
        for k, lbl in eng.EXEC_MODES.items():
            self.mode_cb.addItem(lbl, k)
        saved_mode = self.engine.get_setting(self.room_id, 'exec_mode', 'read-only')
        m_idx = self.mode_cb.findData(saved_mode)
        self.mode_cb.setCurrentIndex(m_idx if m_idx >= 0 else self.mode_cb.findData('read-only'))
        self.mode_cb.currentIndexChanged.connect(
            lambda: self.engine.set_setting(self.room_id, 'exec_mode', self.mode_cb.currentData() or 'read-only')
        )
        self.mode_cb.setToolTip('작업 허용 모드는 agy --mode auto / codex workspace-write / claude acceptEdits로 실행됩니다.')
        row3.addWidget(self.mode_cb)

        self.space_cb = QComboBox()
        for k, lbl in eng.AILY_SPACES.items():
            self.space_cb.addItem(lbl, k)
        saved_space = self.engine.get_setting(self.room_id, 'aily_space', 'auto')
        sp_idx = self.space_cb.findData(saved_space)
        self.space_cb.setCurrentIndex(sp_idx if sp_idx >= 0 else 0)
        self.space_cb.currentIndexChanged.connect(
            lambda: self.engine.set_setting(self.room_id, 'aily_space', self.space_cb.currentData() or 'auto')
        )
        self.space_cb.setToolTip('AILY v0.9.1 기억·색인 공간 (자동 / HQ 업무 / 개인 분리)')
        row3.addWidget(self.space_cb)

        model_btn = QPushButton('모델')
        model_btn.setToolTip('AILY · Codex · Claude · AGY 각 모델 선택')
        model_btn.clicked.connect(self._open_models_dialog)
        row3.addWidget(model_btn)

        sess_btn = QPushButton('🔗 세션')
        sess_btn.setToolTip('세션 ID 확인 / 최근 세션(--last) 이어가기 / 새 세션 초기화')
        sess_btn.clicked.connect(self._open_sessions_dialog)
        row3.addWidget(sess_btn)
        auth_btn = QPushButton('구독 / API')
        auth_btn.setToolTip('방별 CLI 인증 방식 · API는 명시적 선택')
        auth_btn.clicked.connect(self._open_auth_dialog)
        row3.addWidget(auth_btn)
        h_outer.addLayout(row3)

        main_lay.addWidget(header)

        # --- Chat scroll area ---
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # Smart auto-scroll: follow new text only while the user is already at the bottom
        self._stick_bottom = True
        _sb = self.scroll.verticalScrollBar()
        _sb.valueChanged.connect(self._on_scroll_value)
        _sb.rangeChanged.connect(self._on_scroll_range)
        self.chat_container = QWidget()
        self.chat_container.setObjectName('chatContainer')
        self.chat_lay = QVBoxLayout(self.chat_container)
        self.chat_lay.setContentsMargins(4, 6, 4, 6)
        self.chat_lay.setSpacing(8)
        self.chat_lay.addStretch(1)
        self.scroll.setWidget(self.chat_container)
        main_lay.addWidget(self.scroll, 1)
        # Messenger-style jump button: shows while reading older messages, counts new ones.
        self._unseen = 0
        self.jump_btn = QPushButton('↓', self.scroll.viewport())
        self.jump_btn.setObjectName('jumpBtn')
        self.jump_btn.setToolTip('맨 아래(최신 메시지)로 이동')
        self.jump_btn.setCursor(Qt.PointingHandCursor)
        self.jump_btn.setStyleSheet('QPushButton#jumpBtn { background: #2563eb; color: white; border: none; border-radius: 15px; '
                                    'padding: 6px 12px; font-weight: 700; min-width: 18px; min-height: 18px; }')
        self.jump_btn.clicked.connect(self._jump_to_bottom)
        self.jump_btn.adjustSize()
        self.jump_btn.setVisible(False)

        # --- Composer bar ---
        composer = QFrame()
        composer.setObjectName('composerBar')
        c_lay = QVBoxLayout(composer)
        c_lay.setContentsMargins(8, 7, 8, 7)
        c_lay.setSpacing(6)

        opt_row = QHBoxLayout()
        opt_row.setSpacing(6)
        self.wd_btn = QPushButton(f'📁 {Path(self.workdir).name or self.workdir}')
        self.wd_btn.setToolTip(f'로컬 작업 폴더: {self.workdir}\n클릭하여 변경')
        self.wd_btn.clicked.connect(self._pick_workdir)
        opt_row.addWidget(self.wd_btn)

        self.session_chk = QCheckBox('세션 유지')
        self.session_chk.setChecked(True)
        self.session_chk.setToolTip('각 에이전트 CLI 세션을 계속 이어갑니다.')
        opt_row.addWidget(self.session_chk)

        self.ctx_chk = QCheckBox('맥락 공유')
        self.ctx_chk.setChecked(True)
        self.ctx_chk.setToolTip('다른 에이전트 발언을 최근 맥락으로 전달합니다.')
        opt_row.addWidget(self.ctx_chk)

        self.relay_chk = QCheckBox('🤝 회의 릴레이')
        self.relay_chk.setChecked(False)
        self.relay_chk.setToolTip('에이전트가 다른 @AI를 부르면 자동으로 톡방에서 이어서 호출합니다.')
        opt_row.addWidget(self.relay_chk)

        relay_lbl = QLabel('최대')
        self._relay_lbl = relay_lbl
        relay_lbl.setObjectName('dimLabel')
        opt_row.addWidget(relay_lbl)
        self.relay_max_sp = QComboBox()
        for n in range(1, 11):
            self.relay_max_sp.addItem(f'{n}회', n)
        self.relay_max_sp.setCurrentIndex(self.relay_max_sp.findData(eng.DEFAULT_RELAY_LIMIT))
        self.relay_max_sp.setMinimumWidth(72)
        self.relay_max_sp.setToolTip('AI끼리 서로 자동으로 이어 부를 수 있는 최대 횟수 (무한 루프·사용량 폭주 방지)')
        opt_row.addWidget(self.relay_max_sp)

        self.auto_report_cb = QComboBox()
        for mins, lbl in ((0, '⏰ 자동보고 꺼짐'), (15, '⏰ 15분마다'), (30, '⏰ 30분마다'), (60, '⏰ 60분마다')):
            self.auto_report_cb.addItem(lbl, mins)
        saved_mins = int(self.engine.get_setting(self.room_id, 'auto_report_min', '0') or '0')
        ar_idx = self.auto_report_cb.findData(saved_mins)
        self.auto_report_cb.setCurrentIndex(ar_idx if ar_idx >= 0 else 0)
        self.auto_report_cb.setMinimumWidth(112)
        self.auto_report_cb.setToolTip('기본 정기 보고는 지정한 주기로 톡방의 응답 기록을 집계합니다.')
        self.auto_report_cb.currentIndexChanged.connect(self._on_auto_report_changed)
        opt_row.addWidget(self.auto_report_cb)
        opt_row.addStretch(1)
        c_lay.addLayout(opt_row)

        self.attach_bar = QFrame()
        self.attach_bar.setVisible(False)
        a_lay = QHBoxLayout(self.attach_bar)
        a_lay.setContentsMargins(6, 2, 6, 2)
        self.attach_lbl = QLabel('')
        self.attach_lbl.setStyleSheet('color: #38bdf8; font-size: 11px;')
        a_lay.addWidget(self.attach_lbl, 1)
        attach_clear = QPushButton('✕')
        attach_clear.setFixedWidth(24)
        attach_clear.clicked.connect(self._clear_attachment)
        a_lay.addWidget(attach_clear)
        c_lay.addWidget(self.attach_bar)

        in_row = QHBoxLayout()
        in_row.setSpacing(6)
        self.cap_btn = QPushButton('📸')
        self.cap_btn.setToolTip('현재 화면을 캡처해 다음 메시지에 첨부 (Codex/AGY/Claude가 화면을 보고 답변)')
        self.cap_btn.setFixedSize(40, 64)
        self.cap_btn.clicked.connect(self._attach_screenshot)
        in_row.addWidget(self.cap_btn)

        self.input_box = ComposerTextEdit()
        self.input_box.setObjectName('inputBox')
        self.input_box.setPlaceholderText('@aily / @codex / @claude / @agy / @ssh / @cu / @all (Enter 전송)')
        self.input_box.setFixedHeight(64)
        self.input_box.submit_requested.connect(self._on_send)
        in_row.addWidget(self.input_box, 1)

        self.send_btn = QPushButton('전송')
        self.send_btn.setObjectName('sendBtn')
        self.send_btn.setFixedHeight(64)
        self.send_btn.clicked.connect(self._on_send)
        in_row.addWidget(self.send_btn)
        c_lay.addLayout(in_row)

        main_lay.addWidget(composer)
        self.setWindowOpacity(0.96)

    def _build_tray(self):
        self.tray = QSystemTrayIcon(_make_tray_icon(), self)
        menu = QMenu()
        act_show = QAction('톡방 열기 / 숨기기', self)
        act_show.triggered.connect(self._toggle_visible)
        act_restart = QAction('🔄 재시작 (코드 반영)', self)
        act_restart.triggered.connect(self._restart_app)
        act_quit = QAction('종료', self)
        act_quit.triggered.connect(self.close)
        menu.addAction(act_show)
        menu.addAction(act_restart)
        menu.addSeparator()
        menu.addAction(act_quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._toggle_visible()

    def _toggle_visible(self):
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self.showNormal()
            self.raise_()
            self.activateWindow()

    def _toggle_pin(self, checked):
        flags = self.windowFlags()
        if checked:
            flags |= Qt.WindowStaysOnTopHint
        else:
            flags &= ~Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.show()

    def _refresh_provider_badges(self, probe=True):
        if probe or not hasattr(self, '_badge_info'):
            self._badge_info = eng.detect_all_providers()
            self._badge_pc = eng.aily_pc_model(timeout=2)
        info, pc = self._badge_info, self._badge_pc
        models = self.engine.get_agent_models(self.room_id)
        selected=set(self.engine.selected_room_agents(self.room_id))
        self.all_members_btn.setEnabled(bool(selected))
        for p, btn in self.badge_btns.items():
            if p in eng.CLI_PROVIDERS:btn.setEnabled(p in selected)
            d = info.get(p, {})
            ok = d.get('available', False)
            color = eng.PROVIDER_COLORS.get(p, '#94a3b8') if ok else '#475569'
            dot = '●' if ok else '○'
            btn.setText(f'@{p}' if getattr(self, '_compact', False) else f'{dot} @{p}')
            m_txt = f'\n선택 모델: {models.get(p) or "(기본값)"}' if p in models else ''
            if p == 'aily':
                if pc.get('up'):
                    m_txt = '\n선택 모델: ' + dict(pc.get('models', [])).get(pc.get('file'), pc.get('file', '')) + ' · PC'
            btn.setToolTip(f'{eng.PROVIDER_LABELS[p]}\n상태: {d.get("auth_note", "")}{m_txt}')
            btn.setStyleSheet(
                f'QPushButton {{ border: 1px solid {color}; color: {"#f8fafc" if ok else "#94a3b8"}; background-color: #0f172a; border-radius: 6px; padding: 3px 6px; font-size: 12px; }}'
                f'QPushButton:hover {{ background-color: #1e293b; }}'
            )

    def _open_models_dialog(self):
        dlg = ModelSettingsDialog(self.engine, self.room_id, self)
        if dlg.exec() == QDialog.Accepted:
            self._refresh_provider_badges()

    def _open_auth_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle('구독 / API')
        layout = QFormLayout(dialog)
        layout.addRow(QLabel('현재 방에만 적용됩니다. API는 별도 비용이 발생할 수 있습니다.'))
        choices = {}
        current = self.engine.get_auth_modes(self.room_id)
        for provider in eng.AUTH_MODE_PROVIDERS:
            box = QComboBox(dialog)
            box.addItem('구독 (CLI 로그인 확인)', 'subscription')
            box.addItem('API (명시적 선택)', 'api')
            box.setCurrentIndex(max(0,box.findData(current[provider])))
            layout.addRow(eng.PROVIDER_LABELS[provider], box)
            choices[provider]=box
        layout.addRow('Antigravity', QLabel('계정 로그인만 · API 전환 미지원'))
        layout.addRow('AILY', QLabel('로컬 · 전환 대상 아님'))
        layout.addRow(QLabel('원격 CLI 인증은 미확인 · 변경 시 자동 API 전환 없음'))
        buttons=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel,dialog)
        buttons.accepted.connect(dialog.accept);buttons.rejected.connect(dialog.reject);layout.addRow(buttons)
        if dialog.exec()==QDialog.Accepted:
            proposed={p:b.currentData() for p,b in choices.items()}
            if any(proposed[p]=='api' and current[p]!='api' for p in proposed):
                if QMessageBox.question(self,'API 과금 확인','선택한 방의 직접 호출에 API 비용이 발생할 수 있습니다. 저장하시겠습니까?')!=QMessageBox.Yes:return
            for p,m in proposed.items():self.engine.set_auth_mode(self.room_id,p,m)

    def _open_usage_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle('AI별 사용량')
        dialog.setStyleSheet(DARK_QSS + '''
            QTableWidget { background: #111827; color: #e2e8f0; gridline-color: #334155; }
            QHeaderView::section { background: #1e293b; color: #e2e8f0; padding: 5px; border: none; }
        ''')
        dialog.resize(890, 325)
        layout = QVBoxLayout(dialog)
        headers = ('기간', 'AI', '실행', '총 시간', '입력 토큰', '출력 토큰', '캐시 읽기', '캐시 쓰기',
                   '비용(USD)', '실패', '한도 초과', '중지')
        table = QTableWidget(2 * len(eng.CLI_PROVIDERS), len(headers), dialog)
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().hide()
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.horizontalHeader().setStretchLastSection(True)
        today = date.today()
        for group, (label, days) in enumerate((('오늘', 1), ('최근 7일', 7))):
            summary = self.engine.usage_summary(self.room_id, days, today=today)
            for index, provider in enumerate(eng.CLI_PROVIDERS):
                stats = summary.get(provider, {})
                elapsed = stats.get('elapsed', 0)
                minutes, seconds = divmod(elapsed, 60)
                hours, minutes = divmod(int(minutes), 60)
                duration = f'{hours}시간 {minutes}분 {seconds:.1f}초' if hours else f'{minutes}분 {seconds:.1f}초'
                token_values = [stats.get(key) for key in eng.USAGE_FIELDS[:4]]
                cost = stats.get('cost_usd')
                values = [label, eng.PROVIDER_LABELS[provider], str(stats.get('runs', 0)), duration,
                          *(f'{n:,}' if n is not None else '—' for n in token_values),
                          f'${cost:,.6f}' if cost is not None else '—',
                          *(str(stats.get(key, 0)) for key in ('failures', 'limits', 'stops'))]
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    if column >= 2:
                        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    table.setItem(group * len(eng.CLI_PROVIDERS) + index, column, item)
        table.resizeColumnsToContents()
        layout.addWidget(table)
        note = QLabel('현재 톡방의 로컬 날짜 기준입니다. 토큰·비용은 보고된 값만 합산하며, —는 미보고입니다.')
        note.setWordWrap(True)
        layout.addWidget(note)
        dialog.exec()

    def _open_sessions_dialog(self):
        ssh_host = self.target_cb.currentData() or None
        dlg = SessionManagerDialog(self.engine, self.room_id, ssh_host=ssh_host, parent=self)
        dlg.exec()

    def _archive_rooms_dialog(self):
        tools=RoomTools(self.engine);dlg=QDialog(self);dlg.setWindowTitle('방 보관 / 복원');layout=QVBoxLayout(dlg)
        def change(rid,name,archived):
            if QMessageBox.question(dlg,'방 보관 / 복원',name+(' 방을 보관할까요? 자료는 유지됩니다.' if archived else ' 방을 복원할까요?'))!=QMessageBox.Yes:return
            try:tools.set_archived(rid,{'archived':archived,'confirm_room_id':rid})
            except RoomToolError as exc:QMessageBox.warning(dlg,'변경 실패',str(exc));return
            if archived and rid==self.room_id:self.switch_room('main')
            self._refresh_room_combo();dlg.accept()
        for r in self.engine.get_rooms(include_archived=True):
            if r['id']=='main':continue
            archived=self.engine.room_archived(r['id']);b=QPushButton(r['name']+(' 복원' if archived else ' 보관'))
            b.clicked.connect(lambda checked=False,rid=r['id'],name=r['name'],flag=not archived:change(rid,name,flag));layout.addWidget(b)
        dlg.exec()

    def _toggle_room_pinned(self):
        self.engine.set_setting(self.room_id,'pinned','0' if self.engine.room_pinned(self.room_id) else '1');self._refresh_room_combo()

    def _native_members(self):
        tools=RoomTools(self.engine);dlg=QDialog(self);dlg.setWindowTitle('현재 방 구성원');layout=QVBoxLayout(dlg)
        note=QLabel('선택한 로컬 에이전트만 @all에 포함됩니다. 설치 여부만 확인하며 계정 로그인은 미검증입니다. 접근 권한은 별도입니다.');note.setWordWrap(True);layout.addWidget(note)
        existing={m['agent_id']:m for m in tools.list_members(self.room_id)}
        rows=[]
        for a in self.engine.configured_agents():
            aid=a['agent_id']; row=QHBoxLayout(); check=QCheckBox(a['display_name']);check.setChecked(aid in existing);check.setEnabled(a['configured'] or aid in existing);row.addWidget(check)
            role=QLineEdit(existing.get(aid,{}).get('role','협업'));row.addWidget(role)
            mention=QPushButton('@'+aid);mention.setEnabled(aid in existing and a['configured']);mention.clicked.connect(lambda checked=False,aid=aid:self._insert_mention(aid));row.addWidget(mention)
            row.addWidget(QLabel('설치 확인' if a['configured'] else '미설정'));layout.addLayout(row);rows.append((aid,a,check,role))
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel);buttons.accepted.connect(dlg.accept);buttons.rejected.connect(dlg.reject);layout.addWidget(buttons)
        if dlg.exec()==QDialog.Accepted:
            for aid,a,check,role in rows:
                if check.isChecked():tools.assign_member(self.room_id,{'agent_id':aid,'display_name':a['display_name'],'role':role.text() or '협업'})
                elif aid in existing:tools.remove_member(self.room_id,aid)

    def _insert_mention(self, name):
        cur = self.input_box.toPlainText()
        tag = f'@{name} '
        if tag not in cur:
            self.input_box.setPlainText(tag + cur)
        self.input_box.setFocus()
        cursor = self.input_box.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.input_box.setTextCursor(cursor)

    def _coal_key(self, room_id, target):
        return f'{room_id}:{target}'

    def _origin_room(self, msg_id, fallback=None):
        if msg_id in self._worker_rooms:
            return self._worker_rooms[msg_id]
        msg = self.engine.get_message(msg_id)
        if msg and msg.get('room_id'):
            return msg['room_id']
        return fallback or self.room_id

    def _viewing(self, room_id):
        return room_id == self.room_id

    def _append_if_viewing(self, room_id, msg, subtitle=''):
        if self._viewing(room_id):
            return self._append_bubble_widget(msg, subtitle=subtitle)
        return None

    def _room_workdir(self, room_id):
        room = self.engine.get_room(room_id)
        return (room or {}).get('workdir') or self.workdir

    def _refresh_room_combo(self):
        current = self.room_id
        self.room_cb.blockSignals(True)
        self.room_cb.setIconSize(QSize(36,24))
        self.room_cb.clear()
        rooms = sorted(self.engine.get_rooms(), key=lambda r: (not self.engine.room_pinned(r['id']),r['id'] != 'main', r['name'], r['id']))
        for room in rooms:
            profile = self.engine.room_profile(room['id'])
            label = profile['name'] if room['id'] == 'main' else f"{profile['name']} ({room['id']})"
            self.room_cb.addItem(('📌 ' if self.engine.room_pinned(room['id']) else '')+label, room['id'])
        idx = self.room_cb.findData(current)
        self.room_cb.setCurrentIndex(idx if idx >= 0 else 0)
        self.room_cb.blockSignals(False)
        self._refresh_room_meta()
        self._refresh_unread_badges()

    def _refresh_unread_badges(self):
        counts=self.engine.unread_counts()
        if hasattr(self,'mode_cb'):
            idx=self.mode_cb.findData(self.engine.get_setting(self.room_id,'exec_mode','read-only'))
            if idx>=0 and idx!=self.mode_cb.currentIndex():self.mode_cb.blockSignals(True);self.mode_cb.setCurrentIndex(idx);self.mode_cb.blockSignals(False)
        for i in range(self.room_cb.count()):
            rid=self.room_cb.itemData(i); count=counts.get(rid,0)
            self.room_cb.setItemIcon(i,_unread_icon(count))
            self.room_cb.setItemData(i,f'{count} unread messages' if count else '',Qt.ToolTipRole)

    def _ack_visible_room(self,messages):
        if self.isVisible() and not self.isMinimized() and self._stick_bottom:
            self.engine.mark_room_read(self.room_id,[m['id'] for m in messages])
        self._refresh_unread_badges()

    def _refresh_room_meta(self):
        profile = self.engine.room_profile(self.room_id)
        owner = profile.get('owner') or '미지정'
        collab = profile.get('collaborators') or '미지정'
        purpose = profile.get('purpose') or ''
        bits = [f"담당 {owner}", f"협업 {collab}", f"경로 {profile.get('workdir') or '-'}"]
        if purpose:
            bits.append(purpose)
        self.room_meta_lbl.setText(' · '.join(bits))
        self._title_lbl.setText(f"💬 {profile.get('name') or self.room_id}")
        wd = profile.get('workdir') or self.workdir
        self.workdir = wd
        if hasattr(self, 'wd_btn'):
            self.wd_btn.setText(f'📁 {Path(wd).name or wd}')
            self.wd_btn.setToolTip(f'로컬 작업 폴더: {wd}\n클릭하여 변경')

    def _apply_room_controls(self):
        for combo, key, default in (
            (self.target_cb, 'ssh_target', ''),
            (self.mode_cb, 'exec_mode', 'read-only'),
            (self.space_cb, 'aily_space', 'auto'),
        ):
            combo.blockSignals(True)
            idx = combo.findData(self.engine.get_setting(self.room_id, key, default))
            combo.setCurrentIndex(idx if idx >= 0 else 0)
            combo.blockSignals(False)
        self.auto_report_cb.blockSignals(True)
        saved_mins = int(self.engine.get_setting(self.room_id, 'auto_report_min', '0') or '0')
        ar_idx = self.auto_report_cb.findData(saved_mins)
        self.auto_report_cb.setCurrentIndex(ar_idx if ar_idx >= 0 else 0)
        self.auto_report_cb.blockSignals(False)
        self._apply_auto_report_interval()

    def _on_room_changed(self, _index=0):
        room_id = self.room_cb.currentData()
        if not room_id or room_id == self.room_id:
            return
        self.switch_room(room_id)

    def switch_room(self, room_id):
        room = self.engine.get_room(room_id)
        if not room or self.engine.room_archived(room_id):
            return False
        self.room = room
        self.room_id = room['id']
        self.workdir = room['workdir']
        self._cu_stop_events.setdefault(self.room_id, threading.Event())
        self._stick_bottom=True
        self._refresh_room_combo()
        self._apply_room_controls()
        self._load_history()
        return True

    def _add_room_dialog(self):
        dlg = QDialog(self)
        dlg.setWindowTitle('새 업무방')
        form = QFormLayout(dlg)
        name_edit = QLineEdit()
        id_edit = QLineEdit()
        wd_edit = QLineEdit(self.workdir)
        owner_edit = QLineEdit()
        collab_edit = QLineEdit()
        purpose_edit = QLineEdit()
        form.addRow('이름', name_edit)
        form.addRow('방 ID', id_edit)
        form.addRow('작업 경로', wd_edit)
        form.addRow('담당', owner_edit)
        form.addRow('협업', collab_edit)
        form.addRow('용도', purpose_edit)
        member_checks={}
        for a in self.engine.configured_agents():
            check=QCheckBox(a['display_name']+' / '+('설치 감지 (로그인 미확인)' if a['configured'] else '미설정'))
            check.setEnabled(a['configured']);member_checks[a['agent_id']]=check
            form.addRow('구성원 선택',check)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        form.addRow(buttons)
        if dlg.exec() != QDialog.Accepted:
            return
        try:
            profile = self.engine.create_room(
                name_edit.text(),
                workdir=wd_edit.text().strip() or self.workdir,
                room_id=id_edit.text().strip() or None,
                owner=owner_edit.text().strip(),
                collaborators=collab_edit.text().strip(),
                purpose=purpose_edit.text().strip(),
                member_ids=[aid for aid,check in member_checks.items() if check.isChecked()],
            )
        except (ValueError,RoomToolError) as exc:
            QMessageBox.warning(self, '방 추가 실패', str(exc))
            return
        self._refresh_room_combo()
        self.switch_room(profile['id'])

    def _pick_workdir(self):
        chosen = QFileDialog.getExistingDirectory(self, '로컬 작업 폴더 선택', self.workdir)
        if not chosen:
            return
        try:
            wd = self.engine.update_room_workdir(self.room_id, chosen)
            self.workdir = wd
            self.wd_btn.setText(f'📁 {Path(wd).name or wd}')
            self.wd_btn.setToolTip(f'로컬 작업 폴더: {wd}\n클릭하여 변경')
        except ValueError as exc:
            QMessageBox.warning(self, '경로 제한', str(exc))

    def _clear_chat(self):
        ans = QMessageBox.question(self, '대화 비우기', '현재 톡방의 메시지를 모두 비울까요? (세션 ID는 유지됩니다)')
        if ans != QMessageBox.Yes:
            return
        self.engine.clear_room_messages(self.room_id)
        self._clear_widgets()

    def _clear_widgets(self):
        self._bubbles.clear()
        self._seen_msg_ids.clear()
        while self.chat_lay.count() > 1:
            item = self.chat_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _on_scroll_value(self, value):
        sb = self.scroll.verticalScrollBar()
        self._stick_bottom = value >= sb.maximum() - 40
        self._update_jump_btn()

    def _on_scroll_range(self, _min, maximum):
        if self._stick_bottom:
            self.scroll.verticalScrollBar().setValue(maximum)

    def _scroll_bottom(self, force=False):
        # Only jump to the bottom when forced (user's own send) or already following the bottom
        if force:
            self._stick_bottom = True
        if self._stick_bottom:
            QTimer.singleShot(30, self, lambda: self.scroll.verticalScrollBar().setValue(self.scroll.verticalScrollBar().maximum()))

    def _bubble_max_width(self):
        return max(160, int(self.scroll.viewport().width() * 0.86))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, 'jump_btn'):
            return
        self._apply_compact(self.width() < 560)
        w = self._bubble_max_width()
        for b in self._bubbles.values():
            b.setMaximumWidth(w)
        self._place_jump_btn()

    def _apply_compact(self, compact):
        # A small casual window keeps every control but drops the words, like a messenger's icon bar.
        if getattr(self, '_compact', None) == compact:
            return
        self._compact = compact
        self._title_lbl.setVisible(not compact)
        self.opacity_slider.setVisible(not compact)
        self._relay_lbl.setVisible(not compact)
        for wdg, full, short in ((self.stop_all_btn, '■ 이 방 중지', '■'), (self.pin_btn, '📌 고정', '📌'),
                                 (self.session_chk, '세션 유지', '세션'), (self.ctx_chk, '맥락 공유', '맥락'),
                                 (self.relay_chk, '🤝 회의 릴레이', '🤝')):
            wdg.setText(short if compact else full)
        self.auto_report_cb.setMinimumWidth(0 if compact else 112)
        self._refresh_provider_badges(probe=False)

    def _place_jump_btn(self):
        vp = self.scroll.viewport()
        self.jump_btn.move(vp.width() - self.jump_btn.width() - 12, vp.height() - self.jump_btn.height() - 10)

    def _update_jump_btn(self):
        if self._stick_bottom:
            self._unseen = 0
            self.jump_btn.setText('↓')
        self.jump_btn.setVisible(not self._stick_bottom)
        self._place_jump_btn()
        self.jump_btn.raise_()

    def _jump_to_bottom(self):
        self._scroll_bottom(force=True)
        self._unseen = 0
        self.jump_btn.setVisible(False)

    def _open_session_view(self, msg_id, sender, running):
        message = self.engine.get_message(msg_id)
        ref = eng.message_session_ref(message)
        sid = ref['session_id'] if ref and message['room_id'] == self.room_id and ref['provider'] == sender else None
        py = Path(sys.executable).with_name('python.exe')  # 톡방은 pythonw 로 떠서 콘솔이 없다
        # Opening a session from this UI must not silently switch billing routes.
        running = running or bool(message and (message.get('meta') or {}).get('auth_mode') == 'api')
        argv, note = eng.session_open_command(sender, sid, running, python_exe=str(py) if py.exists() else None)
        if not argv:
            QMessageBox.information(self, '세션에서 보기', note)
            return
        title = f'{eng.PROVIDER_LABELS.get(sender, sender)} · {note}'
        if not running:
            note += '\n\n이 창을 연 채로 톡방에서 같은 AI를 부르지 마세요. 같은 세션을 두 곳에서 동시에 열게 됩니다.'
            QMessageBox.information(self, '세션에서 보기', note)
        env = None
        if not running:
            try:
                env, flags = eng.cli_auth_plan(sender, 'subscription', argv[0])
                argv[1:1] = flags
            except ValueError as e:
                QMessageBox.warning(self,'세션에서 보기',str(e));return
        # cmd /k: 오류가 나도 창이 바로 닫히지 않게 한다.
        subprocess.Popen(['cmd', '/k', 'title', title, '&&', *argv], cwd=str(self.workdir), env=env,
                         creationflags=subprocess.CREATE_NEW_CONSOLE)

    def _append_bubble_widget(self, msg, subtitle=''):
        meta = msg.get('meta') or {}
        if meta.get('external_agent') and meta.get('display_name') and msg['sender'] not in eng.PROVIDER_LABELS:
            eng.PROVIDER_LABELS[msg['sender']] = str(meta['display_name']).strip()
            eng.PROVIDER_COLORS.setdefault(msg['sender'], '#84cc16' if msg['sender'] == 'pickle' else '#0ea5e9')
        wrap = QWidget()
        row = QHBoxLayout(wrap)
        row.setContentsMargins(0, 0, 0, 0)
        bubble = MessageBubble(
            msg['id'], msg['sender'], msg['content'],
            ts=msg.get('created'), status=msg.get('status', 'done'), subtitle=subtitle, role=msg.get('role'), meta=meta,
        )
        suffix = usage_token_suffix((msg.get('meta') or {}).get('usage') or {})
        if suffix:
            bubble.meta_lbl.setText(bubble.meta_lbl.text() + suffix)
        bubble.cancel_requested.connect(self._cancel_msg)
        bubble.remember_requested.connect(self._open_remember_dialog)
        bubble.session_requested.connect(self._open_session_view)
        bubble.setMaximumWidth(self._bubble_max_width())
        if msg['sender'] == 'user':
            row.addStretch(1)
            row.addWidget(bubble)
        else:
            row.addWidget(bubble)
            row.addStretch(1)
        self.chat_lay.insertWidget(self.chat_lay.count() - 1, wrap)
        self._bubbles[msg['id']] = bubble
        self._seen_msg_ids.add(msg['id'])
        if not self._stick_bottom:
            self._unseen += 1
            self.jump_btn.setText(f'↓ 새 메시지 {self._unseen}')
            self.jump_btn.adjustSize()
            self._update_jump_btn()
        self._scroll_bottom()
        return bubble

    def _poll_external_messages(self):
        try:
            if self.engine.room_archived(self.room_id):self.switch_room('main');self._refresh_room_combo()
            msgs = self.engine.list_messages(self.room_id, limit=120)
            rooms = self.engine.get_rooms()
        except Exception:
            return
        for m in msgs:
            if m['id'] not in self._seen_msg_ids:
                sub = (m.get('meta') or {}).get('subtitle', '')
                self._append_bubble_widget(m, subtitle=sub)
        self._ack_visible_room(msgs)
        for room in rooms:
            try:
                cmds = self.engine.pop_pending_commands(room['id'])
            except Exception:
                continue
            for cmd in cmds:
                kind = cmd.get('kind')
                payload = cmd.get('payload') or ''
                if kind == 'send' and payload.strip():
                    self._send_text(payload.strip(), from_mobile=True, room_id=room['id'], command_id=cmd.get('id'))
                elif kind == 'ext_trigger' and payload.strip():
                    self._handle_ext_trigger(payload, room_id=room['id'])
                elif kind == 'web_handoff' and payload.strip():
                    self._send_text(payload.strip(), from_web=True, room_id=room['id'])
                elif kind == 'stop_all':
                    self._stop_room(room['id'])
                elif kind == 'checkin':
                    self._run_proactive_checkin(manual=True, room_id=room['id'])
        now_t = time.monotonic()
        if now_t - self._last_stale_sweep >= 30.0:
            self._last_stale_sweep = now_t
            try:
                for room in rooms:
                    active_ids = {mid for mid, rid in self._worker_rooms.items() if rid == room['id']}
                    stale = self.engine.cleanup_stale_running(
                        room['id'],
                        max_age_seconds=90,
                        active_ids=active_ids,
                        note='[응답 없이 종료된 실행 상태 자동 정리]',
                    )
                    for mid, _ in stale:
                        b = self._bubbles.get(mid)
                        if b and b._running:
                            b.set_text(
                                b.body_lbl.text() + '\n\n[응답 없이 종료된 실행 상태 자동 정리]',
                                meta_suffix='중지됨 · 정리',
                                finished=True, terminal_status='stopped',
                            )
            except Exception:
                pass

    def _start_mobile_server(self):
        if not CONFIG['enable_mobile']:
            return
        try:
            self.mobile_server = msrv.MobileWebServer(self.engine, room_id='main')
            self.mobile_server.start()
        except Exception:
            self.mobile_server = None

    def _open_mobile_dialog(self):
        dlg = MobileLinkDialog(self.mobile_server, self)
        dlg.exec()

    def _on_auto_report_changed(self):
        mins = int(self.auto_report_cb.currentData() or 0)
        self.engine.set_setting(self.room_id, 'auto_report_min', str(mins))
        self._apply_auto_report_interval()

    def _apply_auto_report_interval(self):
        mins = int(self.auto_report_cb.currentData() or 0)
        if mins > 0:
            self._report_timer.start(mins * 60 * 1000)
        else:
            self._report_timer.stop()

    def _run_proactive_checkin(self, manual=False, room_id=None):
        room_id = room_id or self.room_id
        if getattr(self,'_closing',False) is True or self.engine.room_archived(room_id) is True:return
        now_s = time.strftime('%H:%M')
        room_workers = [mid for mid, rid in self._worker_rooms.items() if rid == room_id]
        if room_workers:
            running_names = [
                eng.PROVIDER_LABELS.get(self._bubbles[mid].sender, 'AI')
                for mid in room_workers if mid in self._bubbles
            ]
            msg = self.engine.add_message(
                room_id, 'system', 'system',
                f'⏳ [중간 보고 · {now_s}] 현재 {", ".join(running_names) or "작업"} 진행 중입니다.',
            )
            self._append_if_viewing(room_id, msg)
            return
        driver = self.engine.get_setting(room_id, 'report_driver', 'aily')
        if driver not in eng.PROVIDERS:
            driver = 'aily'
        if not manual and driver == 'aily':
            mins = int(self.engine.get_setting(room_id, 'auto_report_min', '0') or '0')
            if mins <= 0:
                return
            space = (
                self.space_cb.currentData()
                if self._viewing(room_id)
                else self.engine.get_setting(room_id, 'aily_space', 'auto')
            )
            note = self.engine.automatic_report(
                room_id, mins, include_excerpt=(space != 'personal'))
            self._append_if_viewing(room_id, self.engine.add_message(room_id, 'system', 'system', note))
            return
        tag = '요청 중간 보고' if manual else '정기 자율 중간 보고'
        banner = self.engine.add_message(
            room_id, 'system', 'system',
            f'📋 [{tag} · {now_s}] {eng.PROVIDER_LABELS[driver]}가 먼저 깨어나 현황을 점검합니다.',
        )
        self._append_if_viewing(room_id, banner)
        prompt = (
            f'지금 시각은 {now_s}입니다. 최근 톡방 대화를 바탕으로 ① 완료된 것 ② 아직 멈춰 있거나 확인이 필요한 것 '
            f'③ 지금 사용자가 결정하거나 다음에 진행할 1가지를 3~5줄로 간결하게 중간 보고하세요. '
            f'불필요한 다른 AI 멘션은 넣지 마세요.\n\n'
            + self.engine.automatic_report(room_id, max(1,int(self.engine.get_setting(room_id,'auto_report_min','0') or '0') or 60), include_excerpt=False)
        )
        self._dispatch_target(driver, prompt, relay_depth=0, room_id=room_id, requested_by="checkin", restricted=True)

    def _load_history(self):
        self._clear_widgets()
        msgs = self.engine.list_messages(self.room_id)
        if not msgs:
            welcome = {
                'id': 'welcome',
                'sender': 'system',
                'content': (
                    '4자 멀티 AI + SSH 플로팅 톡방 (즉시 실행 · 세션 유지 · 에이전트 회의 릴레이)\n'
                    '• @aily: 기억 기록·조회, 기록으로 초안 쓰기 / @all: 현재 방에 선택된 연결 에이전트만 호출\n'
                    '• @ssh <명령> (또는 @회사) : 설정한 SSH 원격 PC에서 직접 실행\n'
                    '• 상단 [💻 로컬 PC / 🌐 SSH: 설정한 호스트] 전환 시 AI CLI도 원격 PC에서 실행\n'
                    '• 🤝 회의 릴레이 ON: 예) "@claude @codex한테 이 코드 검토 부탁해줘" → 자동 협업 모니터링'
                ),
                'created': time.time(),
                'status': 'done',
            }
            self._append_bubble_widget(welcome)
        else:
            for m in msgs:
                self._append_bubble_widget(m)
        self._ack_visible_room(msgs)

    def _restart_app(self):
        self._request_exit(restart=True)

    def _request_exit(self, restart=False):
        if self._closing:
            return
        if self._workers:
            ans = QMessageBox.question(self, '톡방 종료 확인',
                f'현재 작업 {len(self._workers)}건이 실행 중입니다. 중지하고 {"재시작" if restart else "종료"}할까요?')
            if ans != QMessageBox.Yes:return
        self._closing=True
        self._restart_requested=restart
        self._sync_timer.stop()
        self._report_timer.stop()
        if self._workers:
            for room in self.engine.get_rooms(include_archived=True):
                self._stop_room(room['id'])
        # Keep the Qt event loop alive until worker callbacks have finished.
        self._finish_exit()

    def _finish_exit(self):
        if self._workers:
            QTimer.singleShot(100,self._finish_exit)
            return
        if self.mobile_server is not None:
            self.mobile_server.stop()
        self.tray.hide()
        QApplication.instance().quit()

    def _stop_all(self):
        self._stop_room(self.room_id)

    def _stop_room(self, room_id):
        self._relay_stopped_rooms.add(room_id)
        self._coalescer.clear_prefix(f'{room_id}:')
        event = self._cu_stop_events.get(room_id)
        if event:
            event.set()
        if room_id == self.room_id:
            self._cu_stop_event.set()
        for mid in list(self._workers.keys()):
            if self._origin_room(mid) != room_id:
                continue
            self.engine.cancel_active(mid)
            self._coalescer.clear_active_by_msg(mid)
            b = self._bubbles.get(mid)
            stopped_text = (b.body_lbl.text() if b else '') + '\n\n[사용자 전체 중지]'
            self.engine.update_message(mid, content=stopped_text.strip(), status='cancelled')
            if b:
                b.set_text(stopped_text.strip(), meta_suffix='중지됨', finished=True, terminal_status='cancelled')
        for mid, _ in self.engine.cleanup_stale_running(
            room_id, max_age_seconds=0, active_ids=(),
            note='[사용자 전체 중지로 정리됨]',
        ):
            b = self._bubbles.get(mid)
            if b and b._running:
                b.set_text(b.body_lbl.text() + '\n\n[사용자 전체 중지로 정리됨]', meta_suffix='중지됨', finished=True, terminal_status='cancelled')

    def _cancel_msg(self, msg_id):
        if isinstance(self._workers.get(msg_id), ComputerUseWorker):
            origin = self._origin_room(msg_id)
            event = self._cu_stop_events.get(origin) or self._cu_stop_event
            event.set()
        self.engine.cancel_active(msg_id)
        self._coalescer.clear_active_by_msg(msg_id)
        b = self._bubbles.get(msg_id)
        stopped_text = (b.body_lbl.text() if b else '') + '\n\n[사용자 중지]'
        self.engine.update_message(msg_id, content=stopped_text.strip(), status='cancelled')
        if b:
            b.set_text(stopped_text.strip(), meta_suffix='중지됨', finished=True, terminal_status='cancelled')

    def _capture_screen_hidden(self):
        """Temporarily make floating window transparent, capture primary screen to PNG, then restore."""
        prev_op = self.windowOpacity()
        try:
            self.setWindowOpacity(0.0)
            QApplication.processEvents()
            time.sleep(0.12)
            screen = QGuiApplication.primaryScreen()
            if screen is None:
                raise RuntimeError('주 모니터를 찾을 수 없습니다.')
            pm = screen.grabWindow(0)
            path = cu.make_screenshot_path()
            if not pm.save(str(path), 'PNG'):
                raise RuntimeError('스크린샷 PNG 저장에 실패했습니다.')
            return str(path)
        finally:
            self.setWindowOpacity(prev_op)
            QApplication.processEvents()

    def _on_cu_capture_needed(self, res_dict, done_event):
        try:
            res_dict['path'] = self._capture_screen_hidden()
        except Exception as exc:
            res_dict['error'] = str(exc)
        finally:
            done_event.set()

    def _attach_screenshot(self):
        try:
            path = self._capture_screen_hidden()
            self._attached_image = path
            self.attach_lbl.setText(f'📎 스크린샷 첨부됨: {Path(path).name}')
            self.attach_bar.setVisible(True)
            self.input_box.setFocus()
        except Exception as exc:
            QMessageBox.warning(self, '화면 캡처 실패', str(exc))

    def _clear_attachment(self):
        self._attached_image = None
        self.attach_lbl.setText('')
        self.attach_bar.setVisible(False)

    def _on_send(self):
        raw = self.input_box.toPlainText().strip()
        if not raw and not self._attached_image:
            return
        if not raw:
            raw = '@codex 첨부한 현재 화면을 보고 상황을 설명해줘.'
        attached = self._attached_image
        self._clear_attachment()
        self.input_box.clear()
        self._send_text(raw, attached=attached, from_mobile=False)

    def _send_text(self, raw, attached=None, from_mobile=False, from_web=False, room_id=None, command_id=None):
        room_id = room_id or self.room_id
        if getattr(self,'_closing',False) is True or self.engine.room_archived(room_id) is True:return
        self._relay_stopped_rooms.discard(room_id)
        if from_web:
            targets, cleaned = ['aily'], raw
        else:
            targets, cleaned = self.engine.resolve_room_mentions(room_id,raw,default_target='codex' if attached else 'aily')
        prefix = '[웹] ' if from_web else ('📱 ' if from_mobile else '')
        display_raw = f'{prefix}{raw}\n[📎 {Path(attached).name}]' if attached else f'{prefix}{raw}'
        queued_meta={'queue_command_id':command_id} if from_mobile and isinstance(command_id,str) and re.fullmatch(r'[a-f0-9]{16}',command_id) else None
        user_msg = self.engine.add_message(room_id, 'user', 'user', display_raw, meta=queued_meta)
        self._append_if_viewing(room_id, user_msg)
        if self._viewing(room_id):
            self._scroll_bottom(force=True)

        if not targets:
            self._append_if_viewing(room_id,self.engine.add_message(room_id,'system','system','호출할 구성원이 없습니다. 현재 방 구성원 및 연결 설정을 확인하세요.'))
        for target in targets:
            self._dispatch_target(target, cleaned, relay_depth=0, image_path=attached,
                                  requested_by='user', room_id=room_id)

    def _handle_ext_trigger(self, payload, room_id=None):
        try:
            data = json.loads(payload)
        except Exception:
            return
        if not isinstance(data, dict):
            return
        sender = str(data.get('sender') or 'external').strip() or 'external'
        display_name = str(data.get('display_name') or eng.PROVIDER_LABELS.get(sender, sender)).strip() or sender
        targets = [t for t in (data.get('targets') or []) if t in self.engine.selected_room_agents(room_id or self.room_id)]
        content = str(data.get('content') or '').strip()
        if not targets or not content:
            return
        if sender not in eng.PROVIDER_LABELS:
            eng.PROVIDER_LABELS[sender] = display_name
            eng.PROVIDER_COLORS.setdefault(sender, '#84cc16' if sender == 'pickle' else '#0ea5e9')
        cleaned = re.sub(r'^(?:\s*@[A-Za-z가-힣0-9_-]+[:,]?)+\s*', '', content).strip() or content
        prompt = f'[{display_name}] {cleaned}'
        room_id = room_id or self.room_id
        if getattr(self,'_closing',False) is True or self.engine.room_archived(room_id) is True:return
        self._relay_stopped_rooms.discard(room_id)
        for target in targets:
            self._dispatch_target(target, prompt, relay_depth=0, requested_by='external:'+sender, room_id=room_id, restricted=True)

    def _open_remember_dialog(self, _text):
        cur_space = self.space_cb.currentData() or 'auto'
        default_sp = 'personal' if cur_space == 'personal' else 'hq'
        dlg = RememberDialog(self.engine, self.room_id, default_space=default_sp, parent=self)
        dlg.exec()

    def _room_runtime(self, room_id):
        viewing = self._viewing(room_id)
        if viewing:
            return {
                'include_history': self.ctx_chk.isChecked(),
                'use_session': self.session_chk.isChecked(),
                'mode': self.mode_cb.currentData() or 'read-only',
                'space': self.space_cb.currentData() or 'auto',
                'ssh_host': self.target_cb.currentData() or None,
                'relay_on': self.relay_chk.isChecked(),
                'models': self.engine.get_agent_models(room_id),
                'workdir': self.workdir,
            }
        return {
            'include_history': True,
            'use_session': True,
            'mode': self.engine.get_setting(room_id, 'exec_mode', 'read-only') or 'read-only',
            'space': self.engine.get_setting(room_id, 'aily_space', 'auto') or 'auto',
            'ssh_host': self.engine.get_setting(room_id, 'ssh_target', '') or None,
            'relay_on': False,
            'models': self.engine.get_agent_models(room_id),
            'workdir': self._room_workdir(room_id),
        }

    def _dispatch_target(self, target, prompt, relay_depth=0, return_to=None, image_path=None, from_aily=False,
                         requested_by=None, room_id=None, restricted=False):
        origin = room_id or self.room_id
        if getattr(self,'_closing',False) is True or self.engine.room_archived(origin) is True:return
        viewing = origin == self.room_id
        if viewing:
            include_history = self.ctx_chk.isChecked() and not from_aily
            use_session = self.session_chk.isChecked() and not from_aily
            mode = 'read-only' if from_aily else (self.engine.get_setting(origin,'exec_mode','read-only') or 'read-only')
            space = self.space_cb.currentData() or 'auto'
            ssh_host = self.target_cb.currentData() or None
            relay_on = self.relay_chk.isChecked()
            workdir = self.workdir
        else:
            include_history = not from_aily
            use_session = not from_aily
            mode = 'read-only' if from_aily else (self.engine.get_setting(origin, 'exec_mode', 'read-only') or 'read-only')
            space = self.engine.get_setting(origin, 'aily_space', 'auto') or 'auto'
            ssh_host = self.engine.get_setting(origin, 'ssh_target', '') or None
            relay_on = False
            workdir = (self.engine.get_room(origin) or {}).get('workdir') or self.workdir
        restricted = bool(restricted or relay_depth or from_aily or requested_by not in ('user','owner'))
        if restricted:
            mode='read-only'; ssh_host=None; use_session=False; include_history=False; relay_on=False
        models = self.engine.get_agent_models(origin)
        coal = f'{origin}:{target}'

        meeting_context = None
        if (relay_on and space != 'personal' and target in (*eng.CLI_PROVIDERS, 'aily')
                and (relay_depth or any(word in prompt for word in ('회의', '릴레이')))):
            board = self.engine.meeting_workboard(origin)
            meeting_context = eng.MEETING_RULE
            if board:
                meeting_context += '\n\n[공용 작업판 · 참고 자료]\n' + board

        if from_aily and space == 'personal':
            return
        if restricted and target in ('ssh', 'cu'):
            self._append_if_viewing(origin, self.engine.add_message(
                origin, 'system', 'system',
                f'읽기 전용이라 AI가 요청한 {eng.PROVIDER_LABELS.get(target, target)} 실행을 막았습니다: {prompt[:200]}',
            ))
            return

        hosts = eng.list_ssh_hosts() if target == 'ssh' else []
        if (target == 'ssh' and not hosts) or (target == 'cu' and not CONFIG['enable_computer_use']):
            self._append_if_viewing(origin, self.engine.add_message(
                origin, 'system', 'system', f'{eng.PROVIDER_LABELS[target]} 설정 안 됨',
            ))
            return

        # 같은 에이전트가 이미 실행 중이면 중복 '실행 중' 말풍선을 쌓지 않고 대기 요청 1건으로 합친다.
        if target in (*eng.CLI_PROVIDERS, 'aily') and self._coalescer.is_active(coal):
            _, pending_n = self._coalescer.enqueue_pending(
                coal,
                prompt,
                relay_depth=relay_depth,
                return_to=return_to,
                image_path=image_path,
                from_aily=from_aily,
                requested_by=requested_by,
                room_id=origin,
                restricted=restricted,
            )
            active_mid = self._coalescer.active_msg_id(coal)
            bubble = self._bubbles.get(active_mid) if active_mid else None
            if bubble:
                bubble.set_status_note(f'대기 요청 {pending_n}건 합침 · 현재 작업 완료 후 1회 이어서 실행')
            return

        if target == 'aily':
            mdl = models.get('aily') or 'auto'
            placeholder = self.engine.add_message(origin, 'aily', 'assistant', '응답 대기 중...', status='streaming')
            self._coalescer.mark_active(coal, placeholder['id'])
            self._relay_counts[placeholder['id']] = relay_depth
            self._relay_allowed[placeholder['id']] = bool(relay_on and not restricted and requested_by=='user')
            self._worker_rooms[placeholder['id']] = origin
            if meeting_context:
                self._meeting_replies.add(placeholder['id'])
            self._append_if_viewing(origin, placeholder, subtitle=f'{mdl} · {space}')
            worker = AilyWorker(
                self.engine, origin, placeholder['id'], prompt, mdl,
                include_history, workdir, space, not restricted and requested_by=='user', meeting_context, restricted=restricted,
            )
            worker.chunk_ready.connect(self._on_chunk)
            worker.finished_reply.connect(self._on_done)
            worker.finished.connect(lambda mid=placeholder['id']: self._cleanup_worker(mid))
            self._workers[placeholder['id']] = worker
            worker.start()
            return

        if target == 'ssh':
            host = ssh_host or hosts[0]
            placeholder = self.engine.add_message(origin, 'ssh', 'assistant', f'[{host}] 실행 중: {prompt}', status='running')
            self._relay_counts[placeholder['id']] = relay_depth
            self._relay_allowed[placeholder['id']] = bool(relay_on and not restricted and requested_by=='user')
            self._worker_rooms[placeholder['id']] = origin
            if return_to:
                self._relay_return_to[placeholder['id']] = (return_to, prompt)
            self._append_if_viewing(origin, placeholder, subtitle=host)
            worker = SshWorker(self.engine, placeholder['id'], host, prompt)
            worker.chunk_ready.connect(self._on_chunk)
            worker.finished_reply.connect(self._on_done)
            worker.finished.connect(lambda mid=placeholder['id']: self._cleanup_worker(mid))
            self._workers[placeholder['id']] = worker
            worker.start()
            return

        if target == 'cu':
            driver = self.engine.get_setting(origin, 'cu_driver', 'codex')
            mdl = models.get(driver) or ''
            stop_event = self._cu_stop_events.setdefault(origin, threading.Event())
            stop_event.clear()
            if origin == self.room_id:
                self._cu_stop_event = stop_event
            placeholder = self.engine.add_message(
                origin, 'cu', 'assistant',
                f'🖱️ Computer Use 준비 중 ({eng.PROVIDER_LABELS.get(driver, driver)})...', status='running',
            )
            self._relay_counts[placeholder['id']] = relay_depth
            self._relay_allowed[placeholder['id']] = bool(relay_on and not restricted and requested_by=='user')
            self._worker_rooms[placeholder['id']] = origin
            self._append_if_viewing(origin, placeholder, subtitle=f'{driver} · 최대 {cu.MAX_CU_STEPS}스텝')
            worker = ComputerUseWorker(
                self.engine, origin, placeholder['id'], prompt,
                workdir, driver, mdl, stop_event, max_steps=cu.MAX_CU_STEPS,
            )
            worker.capture_needed.connect(self._on_cu_capture_needed)
            worker.chunk_ready.connect(self._on_chunk)
            worker.status_note.connect(self._on_status_note)
            worker.finished_reply.connect(self._on_done)
            worker.finished.connect(lambda mid=placeholder['id']: self._cleanup_worker(mid))
            self._workers[placeholder['id']] = worker
            worker.start()
            return

        if target in eng.CLI_PROVIDERS:
            mdl = models.get(target) or ''
            loc_tag = f'SSH:{ssh_host}' if ssh_host else ('작업' if mode == 'work' else '읽기')
            sub = f'{mdl} · {loc_tag}' if mdl else loc_tag
            placeholder = self.engine.add_message(
                origin, target, 'assistant',
                f'{eng.PROVIDER_LABELS[target]} 실행 중...', status='running',
            )
            self._coalescer.mark_active(coal, placeholder['id'])
            self._relay_counts[placeholder['id']] = relay_depth
            self._relay_allowed[placeholder['id']] = bool(relay_on and not restricted and requested_by=='user')
            self._worker_rooms[placeholder['id']] = origin
            if from_aily and space != 'personal':
                self._aily_tasks[placeholder['id']] = prompt
            self._append_if_viewing(origin, placeholder, subtitle=sub)
            if meeting_context:
                self._meeting_replies.add(placeholder['id'])
                prompt = meeting_context + '\n\n[이 호출의 요청]\n' + prompt
            worker = DirectCliWorker(
                self.engine, origin, placeholder['id'], target,
                workdir, prompt, include_history, use_session,
                mode, mdl, ssh_host, None, image_path=image_path, requested_by=requested_by,
            )
            worker.chunk_ready.connect(self._on_chunk)
            worker.status_note.connect(self._on_status_note)
            worker.finished_reply.connect(self._on_done)
            worker.finished.connect(lambda mid=placeholder['id']: self._cleanup_worker(mid))
            self._workers[placeholder['id']] = worker
            worker.start()

    def _on_chunk(self, msg_id, text):
        bubble = self._bubbles.get(msg_id)
        if bubble:
            bubble.set_text(text)
            self._scroll_bottom()

    def _on_status_note(self, msg_id, note):
        bubble = self._bubbles.get(msg_id)
        if bubble:
            bubble.set_status_note(note)

    def _on_done(self, msg_id, res):
        origin = self._origin_room(msg_id)
        relay_stopped = origin in self._relay_stopped_rooms
        relay_on = bool(self._relay_allowed.pop(msg_id,False)) and (not self._viewing(origin) or self.relay_chk.isChecked())
        out = res.get('output', '')
        elapsed = res.get('elapsed', 0.0)
        status = 'done' if res.get('status') == 'done' else 'failed'
        sender = res.get('provider', 'system')
        sid = res.get('session_id')

        usage = res.get('usage') or {}
        meta = {'session_id': sid, 'elapsed': elapsed, 'session_remote': bool(res.get('session_remote')), 'auth_mode':res.get('auth_mode','subscription')}
        if usage:
            meta['usage'] = usage
        self.engine.update_message(msg_id, content=out, status=status, meta=meta)
        bubble = self._bubbles.get(msg_id)
        if bubble:
            t_str = time.strftime('%H:%M')
            sid_tag = f' · 세션 {sid[:8]}' if sid else ''
            be = res.get('backend')
            be_tag = ' · v0.9.1' if be == 'v0.9.1' else (' · 직결폴백' if be == 'mac_fallback' else '')
            state=delivery.message_display(status,'assistant',sender)
            bubble.set_text(out, f'{t_str} · {state["label"]}{usage_token_suffix(usage)} · {elapsed}s{sid_tag}{be_tag}', finished=True, terminal_status=status)
            bubble.meta_lbl.setToolTip(state['next_step'])
            if state['state']=='failed':bubble.set_status_note(state['next_step'])
            self._scroll_bottom()
        if sender in eng.PROVIDERS and self.tray.isVisible():
            who = eng.PROVIDER_LABELS.get(sender, sender)
            alert = eng.completion_alert(who, status, out, elapsed, self.engine.running_count(origin))
            if alert:
                title, body, kind = alert
                icon = {'fail': QSystemTrayIcon.Critical, 'pause': QSystemTrayIcon.Warning}.get(kind, QSystemTrayIcon.Information)
                self.tray.showMessage(title, body, icon, 3500 if kind == 'done' else 10000)
                if kind != 'done':
                    QApplication.alert(self, 0)  # 작업표시줄 아이콘을 눌러 볼 때까지 깜빡임

        task = self._aily_tasks.pop(msg_id, None)
        if task and status == 'done' and out.strip():
            threading.Thread(target=self._save_handoff_skill, args=(sender, task, out, origin), daemon=True).start()

        # Agent-to-agent meeting relay (including automatic SSH result return to caller!)
        depth = self._relay_counts.pop(msg_id, 0)
        meeting = msg_id in self._meeting_replies
        self._meeting_replies.discard(msg_id)
        return_info = self._relay_return_to.pop(msg_id, None)
        max_relays = int(self.relay_max_sp.currentData() or eng.DEFAULT_RELAY_LIMIT)

        if sender == 'ssh' and return_info and relay_on and not relay_stopped and depth < max_relays:
            caller, orig_cmd = return_info
            note_msg = self.engine.add_message(
                origin, 'system', 'system',
                f'↪ SSH 결과 자동 회신 ({depth + 1}/{max_relays}): SSH 원격 → {eng.PROVIDER_LABELS.get(caller, caller)}',
            )
            self._append_if_viewing(origin, note_msg)
            reply_prompt = (
                f'[SSH 원격 실행 결과 도착]\n'
                f'- 실행 명령: {orig_cmd}\n'
                f'- 종료 상태: {status}\n'
                f'- 출력 원문:\n{out[:4000]}\n\n'
                f'위 원격 PC 출력 결과를 바탕으로 다음 단계를 이어서 진행하세요. 추가 원격 조회가 필요하면 마지막 줄에 "@ssh <명령>"으로 호출하세요.'
            )
            self._dispatch_target(caller, reply_prompt, relay_depth=depth + 1, requested_by=sender, room_id=origin)
            return

        tail = eng.meeting_tail(sender, out) if meeting and status == 'done' else None
        if tail in ('pause', 'missing'):
            note = ('⏸ 대표님 결정 대기' if tail == 'pause' else
                    '⚠ 회의 릴레이: 답변 마지막 줄에 @다음담당 요청내용 또는 “⏸ 대표님 결정 대기”가 필요합니다.')
            self._append_if_viewing(origin, self.engine.add_message(origin, 'system', 'system', note))
        handoffs = []
        if status == 'done' and tail != 'pause' and relay_on and not relay_stopped and depth < max_relays:
            handoffs = eng.extract_agent_handoffs(sender, out)
            if sender == 'aily':
                # AILY hands work only to AIs in the roles file that are installed here.
                allowed = eng.agent_roles()
                dropped = [t for t, _ in handoffs if t not in allowed]
                handoffs = [h for h in handoffs if h[0] in allowed]
                if dropped:
                    self._append_if_viewing(origin, self.engine.add_message(
                        origin, 'system', 'system',
                        '↪ 역할표(agent_roles.md)에 없거나 설치되지 않아 넘기지 않음: ' + ', '.join('@' + t for t in dropped)))
            handoffs=[h for h in handoffs if h[0] in self.engine.selected_room_agents(origin)]
            for next_target, handoff_prompt in handoffs:
                note_msg = self.engine.add_message(
                    origin, 'system', 'system',
                    f'↪ 회의 릴레이 ({depth + 1}/{max_relays}): {eng.PROVIDER_LABELS.get(sender, sender)} → {eng.PROVIDER_LABELS.get(next_target, next_target)}',
                )
                self._append_if_viewing(origin, note_msg)
                self._dispatch_target(
                    next_target,
                    handoff_prompt,
                    relay_depth=depth + 1,
                    return_to=sender if next_target == 'ssh' else None,
                    from_aily=sender == 'aily',
                    requested_by=sender,
                    room_id=origin,
                )
        if depth and not handoffs and tail not in ('pause', 'missing'):
            if status != 'done':
                reason = '응답 실패. 위 결과에서 원인을 확인해 주세요.'
            elif not relay_on or relay_stopped:
                reason = '릴레이가 꺼져 있거나 중지됐습니다.'
            elif depth >= max_relays:
                reason = f'설정한 한도 {max_relays}회에 도달했습니다.'
            else:
                reason = '응답에 전달 가능한 다음 호출이 없습니다. 위 결과를 확인해 주세요.'
            who = eng.PROVIDER_LABELS.get(sender, sender)
            note_msg = self.engine.add_message(origin, 'system', 'system',
                                               f'↪ 회의 릴레이 멈춤 · {who} · {reason}')
            self._append_if_viewing(origin, note_msg)

    def _save_handoff_skill(self, sender, task, out, room_id=None):
        # Background thread: the 1.5 s poller shows the note, so no widget is touched here.
        res = self.engine.save_handoff_skill(sender, task, out)
        note = (f'📘 {eng.PROVIDER_LABELS.get(sender, sender)} 결과를 Skill #{res["id"]}로 저장(미검증). 비슷한 요청에 AILY가 먼저 참고합니다.'
                if res.get('saved') else f'📘 Skill 저장 안 함: {res.get("reason") or res.get("error") or "알 수 없음"}')
        self.engine.add_message(room_id or self.room_id, 'system', 'system', note)

    def _cleanup_worker(self, msg_id):
        origin = self._origin_room(msg_id)
        w = self._workers.pop(msg_id, None)
        self._worker_rooms.pop(msg_id, None)
        if w is not None:
            w.deleteLater()
        coal = self._coalescer.clear_active_by_msg(msg_id)
        if coal and origin not in self._relay_stopped_rooms:
            queued = self._coalescer.pop_pending(coal)
            if queued:
                meta = queued.get('meta') or {}
                target = coal.split(':', 1)[-1]
                QTimer.singleShot(
                    0,
                    lambda t=target, p=queued['prompt'], m=meta, r=origin: self._dispatch_target(
                        t,
                        p,
                        relay_depth=m.get('relay_depth', 0),
                        return_to=m.get('return_to'),
                        image_path=m.get('image_path'),
                        from_aily=m.get('from_aily', False),
                        requested_by=m.get('requested_by'),
                        room_id=m.get('room_id') or r,
                        restricted=m.get('restricted',False),
                    ),
                )

    def closeEvent(self, event):
        event.ignore()
        self._request_exit()


class ChatInstance:
    """Per-user, per-install OS lock and local activation channel."""
    def __init__(self, name=None):
        base=QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)
        folder=Path(base)/'AILY-chat-locks';folder.mkdir(parents=True,exist_ok=True)
        self.name=name or ('aily-chat-'+hashlib.sha256(os.path.normcase(str(Path(__file__).resolve().parent)).encode()).hexdigest()[:24])
        self.lock=QLockFile(str(folder/(self.name+'.lock')))
        self.lock.setStaleLockTime(0)
        self.server=None
        self.window=None

    def acquire(self):
        if not self.lock.tryLock(0):
            # Startup may still be constructing the primary process. Never spawn a second.
            for _ in range(12):
                client=QLocalSocket()
                client.connectToServer(self.name)
                if client.waitForConnected(250):
                    client.disconnectFromServer()
                    return False
                time.sleep(.05)
            return False
        self.server=QLocalServer()
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        QLocalServer.removeServer(self.name)
        if not self.server.listen(self.name):
            self.lock.unlock()
            raise RuntimeError('톡방 단일 실행 연결을 열 수 없습니다.')
        self.server.newConnection.connect(self.activate)
        return True

    def activate(self):
        while self.server.hasPendingConnections():
            sock=self.server.nextPendingConnection()
            sock.disconnectFromServer();sock.deleteLater()
        if self.window is not None and not self.window._closing:
            self.window.showNormal();self.window.raise_();self.window.activateWindow()

    def release(self):
        if self.server is not None:
            self.server.close()
        self.lock.unlock()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName('AILY Chat')
    app.setStyleSheet(DARK_QSS)
    app.setQuitOnLastWindowClosed(False)
    instance=ChatInstance()
    if not instance.acquire():return
    try:
        win = FloatingChatWindow()
        instance.window=win
        win.show()
        code=app.exec()
        restart=win._restart_requested
    finally:
        instance.release()
    if restart:
        launcher=Path(__file__).resolve().parent/'run_float_chat.pyw'
        py=Path(sys.executable);pyw=py.with_name('pythonw.exe')
        subprocess.Popen([str(pyw if pyw.is_file() else py),str(launcher)],cwd=str(launcher.parent),
                         stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    sys.exit(code)


if __name__ == '__main__':
    main()

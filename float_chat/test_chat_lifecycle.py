"""Synthetic Qt lifecycle tests; never start the live chat or model."""
import os,sys,tempfile,subprocess,unittest,secrets
from unittest.mock import MagicMock,patch
os.environ['QT_QPA_PLATFORM']='offscreen'
from PySide6.QtWidgets import QApplication,QMessageBox
from PySide6.QtGui import QCloseEvent
from PySide6.QtTest import QTest
import app

class ChatLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])
        cls.qt.setApplicationName('AILY Lifecycle Test')

    def test_close_requests_exit(self):
        win=MagicMock();event=QCloseEvent()
        app.FloatingChatWindow.closeEvent(win,event)
        self.assertFalse(event.isAccepted());win._request_exit.assert_called_once_with()

    def test_busy_exit_confirmation_and_drain(self):
        win=MagicMock();win._closing=False;win._workers={'fixture':object()}
        with patch.object(app.QMessageBox,'question',return_value=QMessageBox.No):
            app.FloatingChatWindow._request_exit(win)
        self.assertFalse(win._closing);win._finish_exit.assert_not_called()
        win.engine.get_rooms.return_value=[{'id':'main'}]
        with patch.object(app.QMessageBox,'question',return_value=QMessageBox.Yes):
            app.FloatingChatWindow._request_exit(win)
        self.assertTrue(win._closing);win._stop_room.assert_called_once_with('main')
        win._sync_timer.stop.assert_called_once();win._report_timer.stop.assert_called_once()
        with patch.object(app.QTimer,'singleShot') as later:
            app.FloatingChatWindow._finish_exit(win)
        later.assert_called_once();win.tray.hide.assert_not_called()

    def test_single_instance_activation(self):
        name='aily-fixture-'+secrets.token_hex(12);primary=app.ChatInstance(name)
        self.assertTrue(primary.acquire())
        primary.window=MagicMock();primary.window._closing=False
        code=("from PySide6.QtWidgets import QApplication; import app,sys;"
              "q=QApplication([]);q.setApplicationName('AILY Lifecycle Test');"
              "i=app.ChatInstance(sys.argv[1]);sys.exit(2 if i.acquire() else 0)")
        try:
            child=subprocess.run([sys.executable,'-c',code,name],capture_output=True,timeout=10)
            self.assertEqual(child.returncode,0,child.stderr)
            for _ in range(20):
                self.qt.processEvents();QTest.qWait(10)
                if primary.window.activateWindow.called:break
            primary.window.activateWindow.assert_called_once()
        finally:primary.release()
        second=app.ChatInstance(name)
        self.assertTrue(second.acquire());second.release()

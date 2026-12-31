import asyncio
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from unittest import TestCase, mock, skipUnless

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
import numpy as np
from scipy.io import wavfile
from PyQt5.QtTest import QTest

from desktop import audio_files as audio
from desktop import cv_server_test as ui


def chapter(book='A', name='chapter1', cv='A'):
    return dict(book_id=book, chapter=name, lines=[dict(role='Role', cv=cv, text='Line')])


class WorkstationTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ui.QApplication.instance() or ui.QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        with mock.patch.object(ui, 'app_dir', return_value=temp.name), \
                mock.patch.object(ui.WSServerThread, 'start'), \
                mock.patch.object(ui.YoushengmiaoProUI, 'init_audio_stream'):
            self.win = ui.YoushengmiaoProUI()
        self.win.cache_dir = temp.name
        self.samples = np.zeros((4800, 1), dtype=np.float32)
        self.addCleanup(self.win.deleteLater)
        self.addCleanup(self.win.timer.stop)
        self.addCleanup(self.win.hide)

    def open_dialogue(self):
        w = self.win
        w.resize(1280, 800)
        w.show()
        data = chapter()
        data['lines'].extend([dict(role='旁白', cv='A', text='Stage directions'),
                              dict(role='Else', cv='B', text='Context'),
                              dict(role='Role', cv='A', text='Next')])
        w.load_script(data)
        self.app.processEvents()
        self.assertEqual(w.cues.count(), 2)
        self.assertEqual(w.script_list.count(), 4)
        self.assertEqual(w.current_line_idx, 0)
        return w

    def record(self, samples):
        w = self.win
        w.action_toggle_record()
        self.assertEqual(w.cue_status(w.current_line_idx)[0], '录制中')
        w.audio_callback(samples, len(samples), None, None)
        w.action_toggle_record()
        self.assertTrue(w.dirty)

    def test_view_switch_preserves_punch_and_preferences(self):
        w = self.open_dialogue()
        self.record(self.samples)
        w.region.setRegion((0.02, 0.07))
        w.region.show()
        w.full.click()
        w.theme_button.click()
        self.app.processEvents()
        self.assertEqual(w.stack.currentWidget(), w.script_list)
        self.assertEqual(w.cue_status(0)[0], '待保存')
        self.assertEqual(w.region.getRegion(), (0.02, 0.07))
        cfg = json.loads(Path(w.config_file).read_text())
        self.assertEqual((cfg['view'], cfg['theme']), ('script', 'light'))
        self.record(np.ones_like(self.samples))
        expected = self.samples.copy()
        expected[960:3360] = 1
        np.testing.assert_array_equal(w.current_audio_array, expected)
        w.studio.click()
        w.btn_undo.click()
        np.testing.assert_array_equal(w.current_audio_array, self.samples)
        self.assertEqual(w.current_line_idx, 0)
        self.assertTrue(w.btn_stop.isEnabled())

    def test_cancel_cue_change_and_block_cv_change(self):
        w = self.open_dialogue()
        self.record(self.samples)
        with mock.patch.object(ui.QMessageBox, 'warning', return_value=ui.QMessageBox.No):
            w.cues.setCurrentRow(1)
            w.action_jump_next_cv()
        w.cv_selector.setCurrentText('B')
        self.assertTrue(w.guide.isVisible())
        self.assertEqual((w.active_cv, w.cv_selector.currentText()), ('A', 'A'))
        self.assertEqual((w.script_list.currentRow(), w.current_line_idx, w.cues.currentRow()), (0, 0, 0))
        self.assertTrue(w.dirty)
        w.btn_stop.click()
        self.assertFalse(w.guide.isVisible())
        self.assertEqual((w.current_line_idx, w.cues.currentRow()), (3, 1))
        self.assertEqual(w.cue_status(0)[0], '已保存')
        self.export()
        self.assertEqual(w.cue_status(0)[0], '已导出')
        self.assertFalse(w.btn_export.isEnabled())

    def test_context_cannot_be_recorded_and_narrow_layout_keeps_cv(self):
        w = self.open_dialogue()
        w.full.click()
        w.script_list.setCurrentRow(2)
        w.action_toggle_record()
        self.assertFalse(w.btn_rec.isEnabled())
        self.assertEqual(w.state, 'IDLE')
        w.studio.click()
        w.resize(800, 550)
        self.app.processEvents()
        self.assertTrue(w.side.isHidden())
        self.assertTrue(w.cv_selector.isVisible())
        w.action_jump_next_cv()
        self.assertTrue(w.btn_rec.isEnabled())
        self.assertEqual(w.current_line_idx, 3)
        w.load_script(chapter(cv='B'))
        w.toggle_theme()
        self.assertTrue(w.guide.isVisible())
        self.assertFalse(w.btn_rec.isEnabled())
        self.assertEqual(w.stack.currentWidget(), w.script_list)

    def test_cache_failure_marked_until_export(self):
        w = self.open_dialogue()
        self.record(self.samples)
        with mock.patch.object(ui, 'write_wav', side_effect=OSError('disk full')), \
                mock.patch.object(ui.QMessageBox, 'warning') as warn:
            w.action_save_and_next()
            warn.assert_called_once()
        self.assertEqual(w.cue_status(0)[0], '仅内存')
        self.export()
        self.assertEqual(w.cue_status(0)[0], '已导出')

    def test_long_audio_rewinds_and_uses_actual_sample_rate(self):
        w = self.open_dialogue()
        w.sample_rate = 44100
        w.action_toggle_record()
        samples = np.zeros((44100 * 8, 1), dtype=np.float32)
        w.audio_callback(samples, len(samples), None, None)
        w.update_waveform()
        self.assertGreater(w.plot_widget.viewRange()[0][0], 0)
        w.action_toggle_record()
        self.assertAlmostEqual(w.plot_widget.viewRange()[0][0], 0)
        self.assertAlmostEqual(w.curve.getData()[0][-1], 8, delta=0.001)
        self.assertTrue(w.scrollbar.isVisible())
        self.assertEqual(w.counter.text(), '00:00.000')

    def test_revised_chapter_cannot_export_with_original(self):
        w = self.open_dialogue()
        original = [dict(line) for line in w.script_lines]
        self.record(self.samples + 0.25)
        w.action_save_and_next()
        w.load_script(chapter(name='chapter2'))
        data = chapter()
        for change in ('text', 'role', 'cv', 'insert'):
            data['lines'] = [dict(line) for line in original]
            if change == 'insert':
                data['lines'].insert(0, dict(role='New', cv='B', text='Extra'))
            else:
                data['lines'][0][change] = 'Changed'
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, '先导出旧稿'):
                w.load_script(data)
            self.assertEqual(w.current_chapter, 'chapter2')
            self.assertEqual(len(w.recorded_takes), 1)
        w.load_script(dict(data, lines=original))
        self.assertEqual(w.cue_status(0)[0], '已保存')
        self.export()
        w.load_script(data)
        self.record(self.samples + 0.5)
        w.action_save_and_next()
        self.export()
        for suffix, value in (('', 0.25), (' (2)', 0.5)):
            rate, data = wavfile.read(self.root / f'A_001_Role_A{suffix}.wav')
            self.assertEqual(data.shape, (len(self.samples) + rate // 2, 2))
            np.testing.assert_array_equal(data[:len(self.samples)], value)

    def test_whole_retake_replaces_shorter_and_longer_audio(self):
        w = self.open_dialogue()
        self.record(self.samples + 0.25)
        w.action_save_and_next()
        for length in (2400, 7200):
            w.action_jump_prev_cv()
            self.assertEqual(w.btn_rec.caption, '重录')
            self.assertFalse(w.region.isVisible())
            new = np.full((length, 1), 0.75, dtype=np.float32)
            w.action_toggle_record()
            w.audio_callback(new, length, None, None)
            w.update_waveform()
            self.assertEqual(w.state, 'RECORDING')
            w.action_toggle_record()
            np.testing.assert_array_equal(w.current_audio_array, new)
            w.action_save_and_next()
            self.assertEqual(len(w.recorded_takes), 1)
            np.testing.assert_array_equal(w.recorded_takes[0]['audio'], new)

    def test_entire_delete_requires_consent_and_can_undo(self):
        w = self.open_dialogue()
        self.record(self.samples)
        with mock.patch.object(ui.QMessageBox, 'warning', return_value=ui.QMessageBox.No) as warn:
            w.btn_delete.click()
            self.assertEqual(warn.call_args.args[-1], ui.QMessageBox.No)
            w.action_jump_next_cv()
            w.cv_selector.setCurrentText('B')
            self.assertFalse(w.close())
        self.assertEqual((w.active_cv, w.current_line_idx), ('A', 0))
        self.assertTrue(w.dirty)
        np.testing.assert_array_equal(w.current_audio_array, self.samples)
        w.action_save_and_next()
        w.action_jump_prev_cv()
        w.region.setRegion((0, 0.1))
        w.region.show()
        with mock.patch.object(ui.QMessageBox, 'warning', return_value=ui.QMessageBox.No):
            w.btn_delete.click()
        self.assertEqual(len(w.recorded_takes), 1)
        with mock.patch.object(ui.QMessageBox, 'warning', return_value=ui.QMessageBox.Yes):
            w.btn_delete.click()
        self.assertFalse(w.recorded_takes)
        w.action_undo()
        self.assertTrue(w.dirty)
        np.testing.assert_array_equal(w.current_audio_array, self.samples)

    def test_short_chapter_in_script_view_with_and_without_cv(self):
        w = self.open_dialogue()
        w.full.click()
        w.action_jump_next_cv()
        self.app.processEvents()
        self.assertEqual(w.current_line_idx, 3)
        w.load_script(chapter(name='short', cv='B'))
        self.app.processEvents()
        self.assertNotIn('4 / 4', w.position.text())
        self.assertFalse(w.btn_rec.isEnabled())
        self.assertEqual(w.script_list.count(), 1)
        w.load_script(chapter(name='short2'))
        self.app.processEvents()
        self.assertIn('1 / 1', w.position.text())
        self.assertTrue(w.btn_rec.isEnabled())

    def test_plot_focus_keys_move_between_active_cv_only(self):
        w = self.open_dialogue()
        for view in (w.studio, w.full):
            view.click()
            self.app.processEvents()
            QTest.mouseClick(w.plot_widget.viewport(), ui.Qt.LeftButton)
            QTest.keyClick(w.plot_widget, ui.Qt.Key_Down)
            self.assertEqual(w.current_line_idx, 3)
            QTest.keyClick(w.plot_widget, ui.Qt.Key_Up)
            self.assertEqual(w.current_line_idx, 0)
        self.record(self.samples)
        with mock.patch.object(ui.QMessageBox, 'warning', return_value=ui.QMessageBox.No):
            QTest.keyClick(w.plot_widget, ui.Qt.Key_Down)
        self.assertEqual(w.current_line_idx, 0)
        self.assertTrue(w.dirty)

    def save(self, book='A', cv='A'):
        self.win.load_script(chapter(book, cv=cv))
        if self.win.active_cv != cv:
            self.win.cv_selector.setCurrentText(cv)
        self.win.action_toggle_record()
        self.win.audio_callback(self.samples, len(self.samples), None, None)
        self.win.action_toggle_record()
        with mock.patch.object(ui.QMessageBox, 'information'):
            self.win.action_save_and_next()

    def export(self):
        with mock.patch.object(ui.QFileDialog, 'getExistingDirectory', return_value=str(self.root)), \
                mock.patch.object(ui.QMessageBox, 'exec_'):
            self.win.action_export()

    @skipUnless(shutil.which('node'), 'Node 22 or later required')
    def test_browser_chapter_bridge(self):
        """Exercise the real WebSocket handler on a private port without audio hardware."""
        w = self.win
        w.auto_next = True
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            port = s.getsockname()[1]
        w.ws_thread.port = port
        server = w.ws_thread._start_server
        async def run_server():
            try:
                await server()
            except asyncio.CancelledError:
                pass
        w.ws_thread._start_server = run_server
        w.ws_thread.start()
        deadline = time.monotonic() + 18
        def wait_until(predicate):
            while not predicate():
                self.assertLess(time.monotonic(), deadline, w.log_box.toPlainText())
                self.app.processEvents()
                time.sleep(.01)
        try:
            wait_until(lambda: str(port) in w.log_box.toPlainText())
            with subprocess.Popen(['node', str(Path(__file__).with_name('test_userscript.cjs')), '--live', '--jump'],
                                  env=dict(os.environ, YSM_TEST_PORT=str(port))) as client:
                try:
                    wait_until(lambda: w.current_chapter == 'Chapter 1')
                    self.assertEqual(w.book_name, '雾港来信')
                    self.record(self.samples)
                    w.action_save_and_next()
                    wait_until(lambda: client.poll() is not None)
                    self.assertEqual(client.returncode, 0)
                    self.assertEqual((w.current_chapter, w.active_cv), ('Chapter 3', 'TestCV'))
                    self.assertEqual(len(w.recorded_takes), 1)
                    self.assertEqual(w.recorded_takes[0]['chapter'], 'Chapter 1')
                finally:
                    if client.poll() is None:
                        client.kill()
        finally:
            if w.ws_thread.loop and w.ws_thread.loop.is_running():
                def cancel():
                    for task in asyncio.all_tasks():
                        task.cancel()
                w.ws_thread.loop.call_soon_threadsafe(cancel)
            w.ws_thread.wait(3000)

    def test_cv_absence_and_busy(self):
        w = self.win
        self.assertEqual(w.load_script(chapter())['line_count'], 1)
        w.load_script(chapter(name='chapter2', cv='B'))
        self.assertFalse(w.active_cv)
        self.assertFalse(w.btn_rec.isEnabled())
        self.assertEqual(w.last_selected_cv, 'A')
        w.load_script(chapter(name='chapter3'))
        self.assertEqual(w.active_cv, 'A')
        self.assertTrue(w.btn_rec.isEnabled())
        w.action_toggle_record()
        with self.assertRaises(ValueError):
            w.load_script(chapter('B'))
        self.assertEqual(w.book_id, 'A')

    def reader(self, name='chapter1', cv='A', **kwargs):
        return dict(chapter('D123', name, cv), _peer='reader', can_navigate=True, **kwargs)

    def test_title_display_memory_correction_and_export(self):
        w = self.win
        w.load_script(self.reader(book_name='原书名'))
        self.assertEqual(w.book.full, '原书名')
        w.switch_view(True)
        self.assertIn('原书名', w.info_label.full)
        def correct():
            dialog = self.app.activeModalWidget()
            dialog.findChild(ui.QLineEdit).setText('雾港来信')
            dialog.accept()
        ui.QTimer.singleShot(0, correct)
        w.chapter_options()
        w.load_script(self.reader())
        self.assertEqual(w.book.full, '雾港来信')
        self.record(self.samples)
        w.action_save_and_next(advance=False)
        self.assertEqual(w.recorded_takes[0]['book'], 'D123')
        self.assertEqual(json.loads(Path(w.config_file).read_text())['book_titles']['D123'], '雾港来信')
        self.export()
        self.assertTrue((self.root / '雾港来信_001_Role_A.wav').exists())
        w.load_script(chapter('D456'))
        self.assertEqual(w.book.full, '未识别书名')

    def test_missing_take_first_then_auto_jump_keeps_saved_takes(self):
        w = self.win
        data = self.reader()
        data['lines'] *= 2
        w.load_script(data)
        w.auto_next = True
        w.action_jump_next_cv()
        with mock.patch.object(w.ws_thread, 'send_to_reader') as send:
            self.record(self.samples)
            w.action_save_and_next()
            self.assertEqual(w.current_line_idx, 0)
            send.assert_not_called()
            self.record(self.samples)
            w.action_save_and_next()
            send.assert_called_once()
            peer, cmd = send.call_args.args
            self.assertEqual((peer, cmd['mode'], cmd['cv']), ('reader', 'cv', 'A'))
            self.assertFalse(w.btn_rec.isEnabled())
            w.action_toggle_record()
            self.assertFalse(w.has_unsaved())
            found = self.reader('chapter3', navigation_id=cmd['navigation_id'])
            for bad in [dict(found, _peer='other'), dict(found, book_id='D456'),
                        dict(found, navigation_id='stale'), self.reader('chapter2', 'B', navigation_id=cmd['navigation_id'])]:
                with self.assertRaises(ValueError):
                    w.load_script(bad)
                self.assertEqual(w.current_chapter, 'chapter1')
            w.load_script(found)
            self.assertEqual(w.current_chapter, 'chapter3')
            self.assertEqual(len(w.recorded_takes), 2)
            self.assertTrue(w.btn_rec.isEnabled())
            self.assertIsNone(w.navigation)

    def test_manual_next_from_completion_and_back_to_saved_chapter(self):
        w = self.win
        w.load_script(self.reader())
        self.record(self.samples)
        w.request_chapter('cv')
        self.assertIsNone(w.navigation)
        def select_next():
            dialog = self.app.activeModalWidget()
            buttons = {b.text(): b for b in dialog.findChildren(ui.QPushButton)}
            buttons['下一章'].click()
        ui.QTimer.singleShot(0, select_next)
        w.action_save_and_next()
        self.assertEqual(w.navigation['mode'], 'next')
        w.load_script(self.reader('chapter2', 'B', navigation_id=w.navigation['navigation_id']))
        self.assertFalse(w.active_cv)
        self.assertEqual(w.last_selected_cv, 'A')
        w.load_script(self.reader())
        self.assertEqual(w.cue_status(0)[0], '已保存')

    def test_cancel_timeout_disconnect_and_late_reply(self):
        w = self.win
        w.load_script(self.reader())
        for cause in ('cancel', 'timeout', 'error', 'disconnect'):
            w.request_chapter('cv')
            result = self.reader('chapter2', navigation_id=w.navigation['navigation_id'])
            if cause == 'cancel':
                w.cancel_nav.click()
            elif cause == 'timeout':
                w.chapter_timer.timeout.emit()
            elif cause == 'error':
                w.navigation_update(dict(result, action='chapter_error', msg='末章'))
            else:
                w.reader_disconnected('reader')
            self.assertIsNone(w.navigation)
            self.assertFalse(w.chapter_timer.isActive())
            self.assertTrue(w.btn_rec.isEnabled())
            with self.assertRaises(ValueError):
                w.load_script(result)
            self.assertEqual(w.current_chapter, 'chapter1')

    def test_same_chapter_across_books_and_cvs(self):
        self.save()
        # Both CVs belong to the same manuscript; reassignment is a revision.
        data = chapter('B')
        data['lines'].extend(chapter('B', cv='C')['lines'])
        self.win.load_script(data)
        for cv in ('A', 'C'):
            self.win.cv_selector.setCurrentText(cv)
            self.record(self.samples)
            with mock.patch.object(ui.QMessageBox, 'information'):
                self.win.action_save_and_next()
        self.assertEqual(len(self.win.recorded_takes), 3)
        self.assertEqual(len(list(self.root.glob('book-*/*.wav'))), 3)
        self.export()
        self.assertEqual(sorted(p.name for p in self.root.glob('*.wav')),
                         ['A_001_Role_A.wav', 'B_001_Role_A.wav', 'B_001_Role_C.wav'])
        self.assertFalse(self.win.recorded_takes)

    def test_failed_mp3_does_not_overwrite(self):
        self.save()
        original = self.root / 'A_001_Role_A.wav'
        original.write_bytes(b'original')
        self.win.export_format = 'MP3'
        with mock.patch('pydub.AudioSegment.export', side_effect=OSError('missing encoder')):
            self.export()
        self.assertEqual(len(self.win.recorded_takes), 1)
        self.assertTrue((self.root / 'A_001_Role_A (2).wav').is_file())
        self.win.export_format = 'WAV'
        self.export()
        self.assertTrue((self.root / 'A_001_Role_A (3).wav').is_file())
        self.assertEqual(original.read_bytes(), b'original')
        self.assertFalse(self.win.recorded_takes)

    def test_failed_group_only_is_retried(self):
        self.save()
        self.save('B')
        def export(folder, key, *args):
            if key[0] == 'B':
                raise PermissionError('locked')
            return audio.export_group(folder, key, *args)
        with mock.patch.object(ui, 'export_group', side_effect=export):
            self.export()
        self.assertEqual([t['book'] for t in self.win.recorded_takes], ['B'])
        self.export()
        self.assertEqual(len(list(self.root.glob('*.wav'))), 2)

    def test_merge_rejects_mismatched_rate(self):
        a, b, out = [self.root / name for name in ('a.wav','b.wav','out.wav')]
        wavfile.write(a, 48000, self.samples)
        wavfile.write(b, 44100, self.samples)
        with self.assertRaisesRegex(ValueError, '44100'):
            audio.merge_wavs([a,b], out)
        self.assertFalse(out.exists())
        wavfile.write(b, 48000, self.samples)
        audio.merge_wavs([a,b], out)
        sr, data = wavfile.read(out)
        self.assertEqual((sr, data.shape), (48000, (57600, 2)))
        self.assertIn(b'cue ', out.read_bytes())

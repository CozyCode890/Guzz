import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import speaker  # noqa: E402
from audio_processing import TimeMap  # noqa: E402

L = speaker.SpeakerTurn


def cfg(**overrides):
    c = config.Config()
    for k, v in overrides.items():
        setattr(c, k, v)
    return c


class TestTimeMap(unittest.TestCase):
    def setUp(self):
        # Giu [10, 20] va [30, 50] cua file goc 60 giay -> audio da cat dai 30 giay.
        self.tmap = TimeMap([(10, 20), (30, 50)], 60)

    def test_to_original(self):
        self.assertEqual(self.tmap.clean_duration, 30)
        self.assertEqual(self.tmap.to_original(0), 10)
        self.assertEqual(self.tmap.to_original(9.5), 19.5)
        self.assertEqual(self.tmap.to_original(10), 30)
        self.assertEqual(self.tmap.to_original(25), 45)
        self.assertEqual(self.tmap.to_original(99), 50)

    def test_to_clean_cut_range_maps_to_next_segment_start(self):
        self.assertEqual(self.tmap.to_clean(5), 0)
        self.assertEqual(self.tmap.to_clean(15), 5)
        self.assertEqual(self.tmap.to_clean(25), 10)
        self.assertEqual(self.tmap.to_clean(40), 20)
        self.assertEqual(self.tmap.to_clean(59), 30)

    def test_untrimmed(self):
        tmap = TimeMap.untrimmed(100)
        self.assertEqual(tmap.to_original(42), 42)
        self.assertEqual(tmap.to_clean(42), 42)


class TestSpeakerTurns(unittest.TestCase):
    def test_sandwich_rule_returns_short_piece_to_lecturer(self):
        items = [L(0, 30, "A"), L(30.5, 31.5, "B"), L(32, 60, "A")]
        changed_count = speaker.smooth(items, list(items), min_sec=0)
        self.assertEqual(changed_count, 1)
        self.assertEqual([l.speaker for l in items], ["A", "A", "A"])
        self.assertEqual(len(speaker.merge_turns(items, 1.0)), 1)

    def test_density_rule_keeps_real_questions(self):
        turns = [L(0, 100, "A"), L(100, 104, "B"), L(104, 110, "A")]
        # Nguoi hoi noi 4 giay trong +-60 giay: tra ve giang vien.
        items = [L(l.start, l.end, l.speaker) for l in turns]
        speaker.smooth(items, turns, sandwich_max=0)
        self.assertEqual(items[1].speaker, "A")
        # Hoi dap qua lai 20 giay thi giu nguyen.
        turns = [L(0, 100, "A"), L(100, 110, "B"), L(110, 115, "A"), L(115, 125, "B")]
        items = [L(l.start, l.end, l.speaker) for l in turns]
        speaker.smooth(items, turns, sandwich_max=0)
        self.assertEqual([l.speaker for l in items], ["A", "B", "A", "B"])

    def test_name_map(self):
        items = [L(0, 5, "S1"), L(5, 60, "S0"), L(60, 65, "S2")]
        self.assertEqual(speaker.build_name_map(items, cfg()),
                         {"S0": "Giảng viên", "S1": "Người hỏi 1", "S2": "Người hỏi 2"})
        self.assertEqual(speaker.build_name_map(items, cfg(diarization_label_main=False,
                                                           diarization_generic_label="Speaker")),
                         {"S1": "Speaker 1", "S0": "Speaker 2", "S2": "Speaker 3"})

    def test_split_by_chunk_and_speaker_map(self):
        items = [L(590, 605, "S0"), L(605, 606, "S1"), L(1300, 1310, "S0")]
        chunks = speaker.split_turns_by_chunk(items, 600, 1200)
        self.assertEqual(chunks, [L(0, 5, "S0"), L(5, 6, "S1")])
        text = speaker.speaker_map_text(chunks, {"S0": "Giảng viên", "S1": "Người hỏi 1"})
        self.assertIn("00:00.0 - 00:05.0  Giảng viên\n00:05.0 - 00:06.0  Người hỏi 1\n", text)
        self.assertEqual(speaker.speakers_in_chunk(chunks, {"S0": "Giảng viên", "S1": "Người hỏi 1"}),
                         ["Giảng viên", "Người hỏi 1"])
        self.assertIn("no speech", speaker.speaker_map_text([], {}))


class TestParsePromptTranscript(unittest.TestCase):
    def test_timestamps_bold_names_and_unnamed_lines(self):
        text = ("[00:05] Giảng viên: Hôm nay học SVM.\n\n"
                "**Người hỏi 1:** Thưa thầy, ví dụ: kernel là gì?\n"
                "Ví dụ: một dòng không có tên\n"
                "[01:02:03]\nGiảng viên:\n\nKernel là hàm.")
        tmap = TimeMap([(100, 5000)])
        result = speaker.parse_prompt_paragraphs(text, ["Giảng viên", "Người hỏi 1"], 600, tmap.to_original)
        self.assertEqual([(d.speaker, d.timestamp, d.content) for d in result], [
            ("Giảng viên", 705, "Hôm nay học SVM."),
            ("Người hỏi 1", None, "Thưa thầy, ví dụ: kernel là gì?"),
            ("Người hỏi 1", None, "Ví dụ: một dòng không có tên"),
            ("Giảng viên", 100 + 600 + 3723, "Kernel là hàm."),
        ])

    def test_format_template(self):
        d = speaker.Paragraph("abc", "Giảng viên", 3725.4, review=True)
        self.assertEqual(speaker.format_paragraph(d, "[{time}] {speaker}: {text}", True, True),
                         "[01:02:05] Giảng viên: [?] abc")
        self.assertEqual(speaker.format_paragraph(d, "[{time}] {speaker}: {text}", False, False),
                         "Giảng viên: abc")
        self.assertEqual(speaker.format_paragraph(d, "{speaker} ({time}): {text}", False, False),
                         "Giảng viên: abc")
        self.assertEqual(speaker.format_paragraph(speaker.Paragraph("x"), "{speaker}: {text}", True, True), "x")
        # Mau cua ban cu ({moc} {nguoi} {noi_dung}) van dung duoc.
        self.assertEqual(speaker.format_paragraph(d, "[{moc}] {nguoi}: {noi_dung}", True, False),
                         "[01:02:05] Giảng viên: abc")


class TestJoinWords(unittest.TestCase):
    def test_assign_smooth_merge(self):
        words = [{"tu": w, "nguoi_noi": None, "bat_dau": i * 0.5, "ket_thuc": i * 0.5 + 0.4}
                 for i, w in enumerate("Hôm nay , chúng ta học ( SVM ) .".split())]
        spans = speaker.words_to_spans(words, offset=100)
        turns = [L(100, 102.2, "S0"), L(102.2, 102.9, "S1"), L(102.9, 200, "S0")]
        speaker.assign_speakers(spans, turns)
        self.assertEqual(spans[5].speaker, "S1")
        speaker.smooth(spans, turns, min_sec=0)
        self.assertTrue(all(c.speaker == "S0" for c in spans))
        speaker.rename_speakers(spans, speaker.build_name_map(spans, cfg(), primary="S0"))
        merged = speaker.merge_spans(spans)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].content, "Hôm nay, chúng ta học (SVM).")
        self.assertEqual(merged[0].speaker, "Giảng viên")
        self.assertEqual(merged[0].start, 100)

    def test_merge_breaks_on_long_pause(self):
        spans = [speaker.Span(0, 1, "a", "X"), speaker.Span(1.2, 2, "b", "X"), speaker.Span(6, 7, "c", "X"),
                 speaker.Span(7, 8, "d", "Y")]
        self.assertEqual([c.content for c in speaker.merge_spans(spans, 60, 3)], ["a b", "c", "d"])


if __name__ == "__main__":
    unittest.main()

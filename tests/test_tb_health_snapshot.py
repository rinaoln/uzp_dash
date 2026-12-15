import json
import unittest
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from uzp_dash.dashboards.tb_health import snapshot, visual


class ForecastSnapshotTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.output = Path(temp.name)
        self.month = "2026-12-31"
        self.report_date = date(2026, 12, 14)

    def save(self, captured_at, forecast, month=None):
        analysis = SimpleNamespace(
            tb_id=0, tb_short="СБ", gosb_cards=[],
            verdict={"rcp": {"fact": forecast, "plan": 1200, "exec": forecast / 1200}},
        )
        snapshot.save(self.output, month or self.month, [analysis], captured_at)
        return analysis

    def test_prefers_seven_day_snapshot_for_same_month(self):
        # Снимок прежнего формата, уже сохранённый на проме.
        folder = self.output / "snapshots"
        folder.mkdir()
        (folder / "tb_health_20261207_230000.json").write_text(json.dumps({
            "built_at": "2026-12-07T23:00:00", "ref_cur": self.month,
            "levels": {"0": {"rcp": {"fc": 1100, "plan": 1200, "exec": 1100 / 1200}}},
        }), encoding="utf-8")
        self.save(datetime(2026, 12, 6, 12, tzinfo=snapshot.MOSCOW), 1000)
        self.save(datetime(2026, 12, 7, 12, tzinfo=snapshot.MOSCOW), 1050)
        self.save(datetime(2026, 12, 7, 23, 30, tzinfo=snapshot.MOSCOW), 950, "2026-11-30")
        self.save(datetime(2026, 12, 13, 12, tzinfo=snapshot.MOSCOW), 1120)
        current = self.save(datetime(2026, 12, 14, 0, 5, tzinfo=snapshot.MOSCOW), 1130)

        base = snapshot.load_base(self.output, self.month, self.report_date)
        current.wow = snapshot.compare(base, current)
        self.assertEqual(current.wow["rcp"]["fc"], 30)
        self.assertIn("Изменение прогноза за неделю (к 07.12.2026)", visual._forecast_change(current, 0))
        self.assertIn("+30 ФЛ", visual._forecast_change(current, 0))

    def test_uses_eight_day_snapshot_if_seven_day_snapshot_is_missing(self):
        self.save(datetime(2026, 12, 6, 12, tzinfo=snapshot.MOSCOW), 1000)
        current = self.save(datetime(2026, 12, 14, 12, tzinfo=snapshot.MOSCOW), 1130)
        base = snapshot.load_base(self.output, self.month, self.report_date)
        current.wow = snapshot.compare(base, current)
        self.assertEqual(current.wow["rcp"]["fc"], 130)
        self.assertIn("к 06.12.2026", visual._forecast_change(current, 0))

    def test_missing_weekly_snapshot_hides_comparison(self):
        self.save(datetime(2026, 12, 5, 12, tzinfo=snapshot.MOSCOW), 1000)
        self.save(datetime(2026, 12, 8, 12, tzinfo=snapshot.MOSCOW), 1050)
        current = self.save(datetime(2026, 12, 14, 12, tzinfo=snapshot.MOSCOW), 1130)
        base = snapshot.load_base(self.output, self.month, self.report_date)
        self.assertIsNone(base)
        current.wow = snapshot.compare(base, current)
        self.assertEqual(visual._forecast_change(current, 0), "")

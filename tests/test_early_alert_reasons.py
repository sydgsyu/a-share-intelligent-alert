import unittest

from scripts.send_ntfy_alerts import valid_early_reason


class EarlyAlertReasonTests(unittest.TestCase):
    def test_risk_requires_leading_indicators(self):
        reason = "价格尚未大幅下跌，但盘中回落且量能放大；行业平均涨幅-0.65%，行业上涨占比仅35%"
        self.assertTrue(valid_early_reason(reason, "risk"))

    def test_score_and_grade_text_is_rejected(self):
        reason = "风险分66分；高风险；未触发市场级风险阈值"
        self.assertFalse(valid_early_reason(reason, "risk"))

    def test_large_decline_alone_is_not_an_early_warning(self):
        reason = "当前跌幅-17.01%；风险确认"
        self.assertFalse(valid_early_reason(reason, "risk"))

    def test_opportunity_requires_volume_and_sector_confirmation(self):
        reason = "趋势保持偏强且价格在MA20上方；窄幅整理、量比低于1，符合缩量蓄势特征；行业平均涨幅0.55%，行业上涨占比68%"
        self.assertTrue(valid_early_reason(reason, "opportunity"))

    def test_opportunity_score_text_is_rejected(self):
        reason = "趋势保持偏强；量比1.2；行业平均涨幅0.5%；机会分88分"
        self.assertFalse(valid_early_reason(reason, "opportunity"))


if __name__ == "__main__":
    unittest.main()

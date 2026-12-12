import unittest
import pandas as pd

from scripts.balanced_scoring import apply_balanced_scores


class BalancedScoringTests(unittest.TestCase):
    def test_missing_data_never_creates_a_high_grade_opportunity(self):
        frame = pd.DataFrame([{
            "代码": "600000", "名称": "样本", "涨跌幅%": 3.0, "成交额": 300000000,
            "量比": 1.8, "换手率%": 4.0, "振幅%": 4.0, "信号": "机会关注",
            "前复权趋势": "", "所属行业": "", "行业样本平均涨跌幅%": "",
            "行业样本数": "", "最新价": 10.3, "今开": 10.0,
        }])
        result = apply_balanced_scores(frame).iloc[0]
        self.assertEqual(result["旧规则信号"], "机会关注")
        self.assertEqual(result["信号"], "普通观察")
        self.assertNotIn(result["机会等级"], ("A重点机会", "B机会观察"))
        self.assertLess(result["机会数据覆盖率%"], 80)

    def test_complete_technical_candidate_can_reach_b_tier_but_not_a_without_fundamentals(self):
        frame = pd.DataFrame([{
            "代码": "600001", "名称": "样本", "涨跌幅%": 3.0, "成交额": 300000000,
            "量比": 1.8, "换手率%": 4.0, "振幅%": 4.0, "信号": "普通观察",
            "前复权趋势": "多头排列", "所属行业": "电子", "行业样本平均涨跌幅%": 1.2,
            "行业样本数": 10, "最新价": 10.3, "今开": 10.0,
        }])
        result = apply_balanced_scores(frame).iloc[0]
        self.assertEqual(result["机会数据覆盖率%"], 80)
        self.assertEqual(result["机会等级"], "B机会观察")
        self.assertEqual(result["信号"], "机会关注")

    def test_risk_overrides_opportunity_and_keeps_legacy_signal(self):
        frame = pd.DataFrame([{
            "代码": "600002", "名称": "样本", "涨跌幅%": -7.5, "成交额": 300000000,
            "量比": 1.0, "换手率%": 20.0, "振幅%": 13.0, "信号": "机会关注",
            "前复权趋势": "空头排列", "所属行业": "地产", "行业样本平均涨跌幅%": -2.0,
            "行业样本数": 10, "最新价": 9.0, "今开": 10.0,
        }])
        result = apply_balanced_scores(frame).iloc[0]
        self.assertEqual(result["信号"], "风险关注")
        self.assertEqual(result["平衡风险等级"], "高风险")
        self.assertEqual(result["旧规则信号"], "机会关注")

    def test_early_risk_warning_before_severe_daily_drop(self):
        frame = pd.DataFrame([
            {"代码":"600010","名称":"回撤样本","涨跌幅%":-2.3,"成交额":180000000,
             "量比":1.6,"换手率%":5.0,"振幅%":3.0,"信号":"普通观察",
             "前复权趋势":"均线交织","所属行业":"","行业样本平均涨跌幅%":"",
             "行业样本数":"","最新价":9.77,"今开":10.0},
            {"代码":"600011","名称":"上涨样本","涨跌幅%":0.4,"成交额":80000000,
             "量比":1.0,"换手率%":2.0,"振幅%":2.0,"信号":"普通观察"},
        ])
        result = apply_balanced_scores(frame).iloc[0]
        self.assertEqual(result["平衡风险等级"], "提前预警")
        self.assertEqual(result["信号"], "风险关注")

    def test_countertrend_strength_is_not_suppressed_by_weak_market(self):
        rows = []
        for i in range(8):
            rows.append({"代码":f"6001{i:02d}","名称":"弱势股","涨跌幅%":-2.0,
                         "成交额":50000000,"量比":1.0,"换手率%":3.0,"振幅%":3.0,
                         "信号":"普通观察","前复权趋势":"偏弱震荡"})
        rows.append({"代码":"600199","名称":"逆势强势","涨跌幅%":1.5,
                     "成交额":350000000,"量比":1.8,"换手率%":4.0,"振幅%":4.0,
                     "信号":"普通观察","前复权趋势":"多头排列"})
        result = apply_balanced_scores(pd.DataFrame(rows))
        winner = result[result["代码"]=="600199"].iloc[0]
        self.assertEqual(winner["市场环境"], "系统性偏弱")
        self.assertEqual(winner["机会等级"], "逆势强势观察")
        self.assertEqual(winner["信号"], "机会关注")

    def test_countertrend_candidate_can_be_flagged_without_daily_history(self):
        rows = []
        for i in range(8):
            rows.append({"代码":f"6002{i:02d}","名称":"弱势股","涨跌幅%":-2.0,
                         "成交额":50000000,"量比":1.0,"换手率%":3.0,"振幅%":3.0,
                         "信号":"普通观察"})
        rows.append({"代码":"600299","名称":"候选股","涨跌幅%":1.5,
                     "成交额":350000000,"量比":1.8,"换手率%":4.0,"振幅%":4.0,
                     "信号":"普通观察"})
        result = apply_balanced_scores(pd.DataFrame(rows))
        candidate = result[result["代码"]=="600299"].iloc[0]
        self.assertEqual(candidate["机会等级"], "逆势强势候选")
        self.assertEqual(candidate["信号"], "机会关注")


if __name__ == "__main__":
    unittest.main()

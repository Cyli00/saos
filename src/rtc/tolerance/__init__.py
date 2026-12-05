"""顺序光学公差分析，面号从物面 0 起，波长用 µm，处方用 mm。

wizard.wizard 生成编辑器行，perturb.perturb 返回单项扰动后的处方。
engine.sensitivity、inverse.inverse_sensitivity 和 statistics.monte_carlo 使用
criteria.Criterion 评价实际追迹结果。differential 模块提供局部微分近似，
plates.fit_plates 用检验样板固定半径并重优化。
"""

from .rows import Row

__all__ = ["Row"]

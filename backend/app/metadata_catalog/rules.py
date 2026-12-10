import re
from typing import Any

from app.dbt_connector.schemas import ParsedModel
from app.models.entities import DbtDomainRule, DbtLayerRule

DEFAULT_LAYER_RULES: list[dict[str, Any]] = [
    {
        "name": "ADS",
        "description": "应用数据层（面向看板与业务报表，最高复用优先级）",
        "match_type": "meta_key",
        "match_pattern": "layer=ads",
        "rule_order": 10,
        "reuse_priority": 100,
    },
    {
        "name": "DWS",
        "description": "汇总数据层（宽表与指标汇总，推荐优先复用）",
        "match_type": "meta_key",
        "match_pattern": "layer=dws",
        "rule_order": 20,
        "reuse_priority": 80,
    },
    {
        "name": "DIM",
        "description": "维度数据层（公共业务维度）",
        "match_type": "meta_key",
        "match_pattern": "layer=dim",
        "rule_order": 25,
        "reuse_priority": 70,
    },
    {
        "name": "DWD",
        "description": "明细数据层（清洗后的业务明细事实）",
        "match_type": "meta_key",
        "match_pattern": "layer=dwd",
        "rule_order": 30,
        "reuse_priority": 50,
    },
    {
        "name": "ODS",
        "description": "原始数据层（严禁 AI 默认绕过数仓分层直接拼接）",
        "match_type": "meta_key",
        "match_pattern": "layer=ods",
        "rule_order": 40,
        "reuse_priority": 10,
    },
    {
        "name": "ADS",
        "description": "应用数据层（按路径或前缀自动识别）",
        "match_type": "name_regex",
        "match_pattern": r"^ads_",
        "rule_order": 110,
        "reuse_priority": 100,
    },
    {
        "name": "DWS",
        "description": "汇总数据层（按路径或前缀自动识别）",
        "match_type": "name_regex",
        "match_pattern": r"^dws_",
        "rule_order": 120,
        "reuse_priority": 80,
    },
    {
        "name": "DIM",
        "description": "维度数据层（按路径或前缀自动识别）",
        "match_type": "name_regex",
        "match_pattern": r"^dim_",
        "rule_order": 125,
        "reuse_priority": 70,
    },
    {
        "name": "DWD",
        "description": "明细数据层（按路径或前缀自动识别）",
        "match_type": "name_regex",
        "match_pattern": r"^dwd_",
        "rule_order": 130,
        "reuse_priority": 50,
    },
    {
        "name": "ODS",
        "description": "原始数据层（按路径或前缀自动识别）",
        "match_type": "name_regex",
        "match_pattern": r"^ods_",
        "rule_order": 140,
        "reuse_priority": 10,
    },
]

DEFAULT_DOMAIN_RULES: list[dict[str, Any]] = [
    {
        "name": "仓储主题",
        "description": "仓库、库存、周转、库龄相关模型",
        "match_type": "meta_key",
        "match_pattern": "domain=warehouse",
        "rule_order": 10,
    },
    {
        "name": "仓储主题",
        "description": "按模型路径或名称匹配仓储库存主题",
        "match_type": "name_regex",
        "match_pattern": r"(warehouse|wms|inventory|turnover|stock)",
        "rule_order": 110,
    },
    {
        "name": "商品主题",
        "description": "商品 SKU、类目与供应链属性",
        "match_type": "name_regex",
        "match_pattern": r"(product|sku|item|catalog)",
        "rule_order": 120,
    },
    {
        "name": "订单销售主题",
        "description": "订单、店铺、销售与交易额",
        "match_type": "name_regex",
        "match_pattern": r"(order|sales|store|shop|trade|gmv)",
        "rule_order": 130,
    },
]

# Rule type priority ensures: manual_override > meta_key > tag > path_regex > name_regex
_MATCH_TYPE_RANK = {
    "manual_override": 0,
    "meta_key": 1,
    "tag": 2,
    "path_regex": 3,
    "name_regex": 4,
}


def _rule_matches(match_type: str, match_pattern: str, model: ParsedModel) -> bool:
    if match_type == "manual_override":
        return model.unique_id == match_pattern or model.name == match_pattern

    if match_type == "meta_key":
        if "=" not in match_pattern:
            return False
        k, v = match_pattern.split("=", 1)
        actual = model.meta.get(k.strip())
        return actual is not None and str(actual).strip().lower() == v.strip().lower()

    if match_type == "tag":
        target = match_pattern.strip().lower()
        return any(t.strip().lower() == target for t in model.tags)

    if match_type == "path_regex":
        if not model.original_file_path:
            return False
        try:
            return bool(re.search(match_pattern, model.original_file_path, re.IGNORECASE))
        except re.error:
            return False

    if match_type == "name_regex":
        try:
            return bool(re.search(match_pattern, model.name, re.IGNORECASE))
        except re.error:
            return False

    return False


def classify_layer(model: ParsedModel, rules: list[DbtLayerRule]) -> tuple[str, int]:
    ordered = sorted(
        rules, key=lambda r: (_MATCH_TYPE_RANK.get(r.match_type, 99), r.rule_order, r.id or 0)
    )
    for rule in ordered:
        if _rule_matches(rule.match_type, rule.match_pattern, model):
            return rule.name, rule.reuse_priority
    return "Unclassified", 0


def classify_domain(model: ParsedModel, rules: list[DbtDomainRule]) -> str:
    ordered = sorted(
        rules, key=lambda r: (_MATCH_TYPE_RANK.get(r.match_type, 99), r.rule_order, r.id or 0)
    )
    for rule in ordered:
        if _rule_matches(rule.match_type, rule.match_pattern, model):
            return rule.name
    return "通用主题"

"""交付稿 Deep-dive 部分：在“平台 | 归因”总表之外，补齐 TTS r-NPS 大面归因稿的其余章节。

- 与头部竞品的 NPS 差距变化（Summary 小结里的“拉近 / 扩大”）
- 分人群变化：NPS 变化最大的人群，以及同期在该人群里变化最多的指标
- 二级指标大表：每个指标组一行，8 列（指标表现、归因、调研相关数据/分人群数据、细分指标变化、下钻题、政策、用户原声、Case）
- 竞品详细归因：竞品各出一份同样的大表
- 专题：静态水平排名与差距、动态趋势、下钻题对比、各平台规则对比表（待 desk research）、社媒原声（外部 AI 指令）
- 人群结构变化小结

数据来自三处：KPI 表（run['kpi_rows']）、平台归因结果（platform_briefs）、可选的 DP 交叉表（tabbook_reader）
和 Raw Data 开放题（verbatim_reader）。没有交叉表或原始数据时，相应列写“待补”，不编造。
措辞沿用平台归因的规则：两期对比只说明同期变化，不写“驱动”“导致”。
"""
from __future__ import annotations

import html
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable

import kpi_anomaly as kpi
import platform_attribution as pa
import verbatim_reader

CLIENT_BRANDS = ('TikTok Shop',)
MIN_SEGMENT_BASE = 50
FLAT_GAP = 1.0
STRUCTURE_STABLE_PT = 5.0
GAP_FLAT_PT = 0.3   # 与竞品差距变化不到 0.3pt 记“基本持平”，不写拉近/扩大
# 分人群和结构小结只看常用的人群分组；会员、品类、AOV 等分组太细，结构里也不写
SEGMENT_GROUP_RE = re.compile(r'年龄|性别|收入|地区|居住地|首购|新老|User\s*类型|用户类型|最常购买渠道|购买渠道|网购总金额|发起|Age|Gender|Income|Region', re.I)
# 合并档（Low+Middle、MEDIUM & High、Others (…)）与单档重复，不单独写
COMPOSITE_SEGMENT_RE = re.compile(r'[A-Za-z一-鿿]\s*\+\s*[A-Za-z一-鿿(]|&|^others|未QC|已QC', re.I)
INITIATED_GROUP_RE = re.compile(r'发起|initiat', re.I)
CATEGORY_GROUP_RE = re.compile(r'品类|category', re.I)
SEGMENT_NAME_ZH = {'male': '男性', 'female': '女性', 'core': '核心地区', 'others': '其他地区'}
INCOME_SEG_ZH = {
    'low': '低收入', 'medium': '中等收入', 'middle': '中等收入', 'high': '高收入',
    'mediumhigh': '中高收入', 'middlehigh': '中高收入', 'lowmiddle': '中低收入',
}

DRILL_DIMENSIONS = (
    (r'seller|商家', '商家质量'),
    (r'shipping fee|运费', '价格与促销'),
    # live 要整词：不然 Delivery（de-live-ry）会被当成内容
    (r'shoppable|content|(?<![a-z])live(?:stream)?(?![a-z])|video|内容|直播|视频', '内容'),
    (r'quality|authentic|质量|正品', '商品质量'),
    (r'deliver|logistic|shipping|物流|配送', '物流配送'),
    (r'return|refund|after.?sales|customer service|售后|退', '售后服务'),
    (r'price|promo|discount|coupon|voucher|价格|促销|优惠', '价格与促销'),
    (r'variety|assortment|丰富', '商品丰富度'),
    (r'search|recommend|搜索|推荐', '搜索与发现'),
    (r'payment|secur|支付|安全', '支付与安全'),
)
TOPIC_RULES = {
    '物流配送': ['卖家发货时限', '超时发货 / 延迟到货的赔付', '物流追踪与到货通知', '配送时效承诺（次日达、当日达）', '自提点 / 包裹柜'],
    '售后服务': ['退货申请时限', '退款到账时效', '退货运费由谁承担', '仅退款 / 免退货退款', '客服渠道（人工、AI 客服）'],
    '价格与促销': ['免运费门槛 / 运费券使用门槛', '平台补贴或运费补贴计划', '价格保护', '本期大促节点与力度'],
    '商品质量': ['正品保障（假一赔 N 等）', '商品审核与抽检', '品牌官方店认证', '货不对板的处理'],
    '商家质量': ['店铺表现评分', '卖家违规处罚（执法政策）', '卖家资质认证', '卖家回复时限'],
    '内容': ['直播、短视频带货规范', 'AIGC 内容标识', '达人 / 主播认证', '内容与商品详情一致性'],
    '支付与安全': ['支付方式（银行卡、钱包、现金、分期）', '货到付款', '账户安全与反诈骗', '个人信息保护'],
    '商品丰富度': ['品类准入', '跨境与本地商品', '新品牌入驻'],
    '搜索与发现': ['搜索与推荐规则', '个性化推荐设置', '广告标识'],
}
COUNTRY_TLD = {'mx': 'com.mx', 'br': 'com.br', 'fr': 'fr', 'es': 'es', 'it': 'it', 'uk': 'co.uk', 'gb': 'co.uk', 'us': 'com',
               'de': 'de', 'jp': 'co.jp', 'japan': 'co.jp', 'my': 'com.my', 'th': 'co.th', 'sg': 'sg', 'id': 'co.id', 'ph': 'ph', 'vn': 'vn'}
# 各平台发布规则和政策的官方页面，给 desk research 和外部 AI 指令用（{tld} 换成国家域名后缀，{cc} 换成国家代码）
OFFICIAL_SOURCES = {
    'TikTok Shop': ['seller-{cc}.tiktok.com（Seller Center 公告、学习中心）', 'TikTok Shop 帮助中心（买家政策）', 'newsroom.tiktok.com'],
    'Amazon': ['sellercentral.amazon.{tld}（卖家公告）', 'amazon.{tld} 帮助与客户服务', 'aboutamazon 新闻稿'],
    'Mercado Libre': ['vendedores.mercadolibre / mercadolivre（卖家中心公告）', 'Mercado Libre 帮助中心（Ayuda / Ajuda）', 'investor.mercadolibre.com'],
    'Shopee': ['seller.shopee.{tld}（卖家中心公告）', 'help.shopee.{tld}'],
    'SHEIN': ['SHEIN 帮助中心（Shipping、Return Policy）', 'sheingroup.com 新闻稿'],
    'TEMU': ['TEMU 帮助中心（Shipping、Return & Refund Policy）', 'seller.temu.com'],
    'Amazon.co.jp': ['sellercentral.amazon.co.jp'],
}


# ---------- 小工具 ----------

def seg(text: Any, style: str = '', url: str = '') -> dict[str, str]:
    item = {'text': str(text)}
    if style:
        item['style'] = style
    if url:
        item['url'] = url
    return item


def para(*segments: dict[str, str]) -> list[dict[str, str]]:
    return [s for s in segments if s.get('text')]


def text_of(paragraphs: list[list[dict[str, str]]]) -> str:
    return '\n'.join(''.join(s.get('text', '') for s in p) for p in paragraphs or [])


def _signed(value: float | None, digits: int = 1) -> str:
    if value is None:
        return ''
    value = round(float(value), digits)
    if value == 0:
        return '0'
    return f'{value:+.{digits}f}'


def _fmt(value: float | None, digits: int = 1) -> str:
    return '' if value is None else f'{float(value):.{digits}f}'


def _sign_style(value: float | None) -> str:
    if value is None or round(float(value), 1) == 0:
        return 'flat'
    return 'up' if value > 0 else 'down'


def _avg(values: list[float]) -> float | None:
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def load_json(path: Any) -> Any:
    try:
        if path and Path(str(path)).is_file():
            return json.loads(Path(str(path)).read_text(encoding='utf-8'))
    except Exception:
        return None
    return None


def client_brand(brands: list[str]) -> str:
    for brand in brands:
        if kpi.canonical_brand(brand) in CLIENT_BRANDS:
            return brand
    return brands[0] if brands else ''


def drill_dimension(drill: dict[str, Any]) -> str:
    text = f"{drill.get('topic_en', '')} {drill.get('topic_zh', '')}"
    for pattern, dimension in DRILL_DIMENSIONS:
        if re.search(pattern, text, re.I):
            return dimension
    return '其他'


def _metric_dimension(qid: str, label: str, dimension_zh: str = '') -> str:
    if not dimension_zh:
        dimension_zh = kpi.DIMENSION_ZH.get(kpi.question_dimension(qid, {}), '')
    return pa._attribution_dimension({'question_id': qid, 'label': label, 'dimension_zh': dimension_zh})


CROSS_GROUP_RE = re.compile(r'\s[x×X]\s|×')


def _is_cross(segment: dict[str, str]) -> bool:
    """交叉分组（如“性别 x 年龄”的 Male - 18-24）：和单维人群内容重叠，只在单维人群不够时补。"""
    return bool(CROSS_GROUP_RE.search(segment.get('group') or ''))


def _segment_platform(label: str) -> str:
    parts = [p.strip() for p in re.split(r'\s+-\s+', label or '') if p.strip()]
    return parts[-1] if len(parts) >= 2 else ''


def _other_platform_segments(segments: list[dict[str, str]], brand: str) -> set[str]:
    """“User 类型”这类分组按平台拆（非30D新客 - TikTok Shop / - Amazon / - Coppel…）：
    放在某平台表里只留这个平台自己的那几档，其他平台的用户不是这个平台的人群。"""
    if not brand:
        return set()
    target = kpi.canonical_brand(brand).lower()
    by_group: dict[str, list[dict[str, str]]] = defaultdict(list)
    for segment in segments:
        if segment['key'] != 'Total' and not re.search(r'年龄|性别|age|gender', segment.get('group') or '', re.I):
            by_group[segment.get('group') or ''].append(segment)
    skip = set()
    for members in by_group.values():
        tails = {s['key']: _segment_platform(s['label']) for s in members}
        mine = {k for k, t in tails.items() if t and kpi.canonical_brand(t).lower() == target}
        for key, tail in tails.items():
            if not tail or key in mine:
                continue
            # 组里有本平台那一档，其余按平台拆的都是别家；没有本平台档时，只去掉认得出的其他平台
            if mine or (kpi.known_brand(tail) and kpi.canonical_brand(tail).lower() != target):
                skip.add(key)
    return skip


def _shares_words(group: str, label: str) -> bool:
    """人群名里已经带了分组的意思（“MEDIUM-HIGH 月收入”之于“家庭月收入”）就不再补分组名。"""
    words = {group[i:i + 2] for i in range(len(group) - 1) if re.match(r'[一-鿿]{2}', group[i:i + 2])}
    return any(w in label for w in words)


def _segment_display(segment: dict[str, str]) -> str:
    label = segment['label']
    name = SEGMENT_NAME_ZH.get(label.strip().lower(), label)
    group = segment.get('group') or ''
    if _is_cross(segment) and re.search(r'性别|gender', group, re.I) and re.search(r'年龄|age', group, re.I):
        gender, _, age = label.partition(' - ')
        gender = SEGMENT_NAME_ZH.get(gender.strip().lower(), gender.strip())
        age = age.strip()
        return f"{gender} {age if age.endswith('岁') else age + '岁'}" if age else gender
    if re.search(r'年龄|age', group, re.I):
        return name if name.endswith('岁') else f'{name}岁'
    if re.search(r'性别|gender', group, re.I):
        return name
    if re.search(r'收入|income', group, re.I):
        zh_income = INCOME_SEG_ZH.get(re.sub(r'[\s\-_]+', '', label).lower())
        if zh_income:
            return zh_income
    if re.search(r'居住地|地区|region', group, re.I):
        return name if '地区' in name else f'{name}地区'
    if re.search(r'购买渠道|渠道', group, re.I):
        return name if '渠道' in name else f'{name}渠道'
    tail = _segment_platform(name)
    if tail and kpi.known_brand(tail):   # “非30D新客 - TikTok Shop”在 TikTok Shop 表里写“非30D新客”就够了
        name = name[:name.rindex(tail)].rstrip(' -')
    if not group or _shares_words(group, name):
        return name
    return f'{name}（{group}）'


def _drop_overlapping_age_bins(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """同一分组里同时有 N+（如 35+）和 N-M（如 35-44）时，保留 N+，去掉下限 ≥N 的细档。"""
    plus_mins: dict[str, int] = {}
    by_group: dict[str, list[str]] = defaultdict(list)
    for item in items:
        group = item.get('group') or ''
        label = str(item.get('label') or item.get('segment') or '').strip()
        by_group[group].append(label)
    for group, labels in by_group.items():
        for label in labels:
            m = re.match(r'^(\d+)\+$', label)
            if m:
                n_str = m.group(1)
                if any(other.startswith(f'{n_str}-') for other in labels):
                    n_val = int(n_str)
                    if group not in plus_mins or n_val < plus_mins[group]:
                        plus_mins[group] = n_val
    if not plus_mins:
        return items
    kept = []
    for item in items:
        group = item.get('group') or ''
        min_n = plus_mins.get(group)
        if min_n is None:
            kept.append(item)
            continue
        label = str(item.get('label') or item.get('segment') or '').strip()
        m_range = re.match(r'^(\d+)-\d+$', label)
        m_plus = re.match(r'^(\d+)\+$', label)
        if (m_range and int(m_range.group(1)) >= min_n) or (m_plus and int(m_plus.group(1)) > min_n):
            continue
        kept.append(item)
    return kept


# ---------- KPI 表 ----------

def total_rows(run: dict[str, Any]) -> dict[str, dict[str, dict[str, Any]]]:
    """{平台: {题号: 全体人群那一行}}"""
    by_brand: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for row in run.get('kpi_rows') or []:
        if (row.get('segment') or kpi.SEGMENT_TOTAL) == kpi.SEGMENT_TOTAL:
            by_brand[row['brand']].setdefault(row['question_id'], row)
    return by_brand


def _tab_brand(tabbook: dict[str, Any] | None, brand: str) -> dict[str, Any] | None:
    if not tabbook:
        return None
    brands = tabbook.get('brands') or {}
    return brands.get(brand) or brands.get(kpi.canonical_brand(brand))


def _table_diff(table: dict[str, Any] | None, rows: dict[str, dict[str, Any]]) -> float | None:
    if not table:
        return None
    diffs = [abs(table[q]['values']['Total'][1] - r['curr']) for q, r in rows.items()
             if q in table and 'Total' in table[q]['values'] and table[q]['values']['Total'][1] is not None and r.get('curr') is not None]
    return (sum(diffs) / len(diffs)) if diffs else None


def pick_metric_table(tab: dict[str, Any] | None, rows: dict[str, dict[str, Any]]) -> tuple[str, float | None]:
    """交叉表里有 T1B、T2B、T1B-B2B 几种口径：选全体人群本期值和 KPI 表最接近的一种。返回（口径, 平均差）。"""
    tables = (tab or {}).get('metric_tables') or {}
    best, best_diff = '', None
    for name, table in tables.items():
        diff = _table_diff(table, rows)
        if diff is not None and (best_diff is None or diff < best_diff):
            best, best_diff = name, diff
    if not best and tables:
        best = 'T1B' if 'T1B' in tables else next(iter(tables))
    return best, best_diff


def _pick_unified_metric_table(tabbook: dict[str, Any] | None, brands: list[str], rows_by_brand: dict[str, dict[str, dict[str, Any]]]) -> str:
    if not tabbook:
        return ''
    candidates: list[str] = []
    for brand in brands:
        tab = _tab_brand(tabbook, brand)
        for name in (tab or {}).get('metric_tables') or {}:
            if name not in candidates:
                candidates.append(name)
    best, best_avg = '', None
    for name in candidates:
        diffs = []
        for brand in brands:
            tab = _tab_brand(tabbook, brand)
            table = ((tab or {}).get('metric_tables') or {}).get(name)
            d = _table_diff(table, rows_by_brand.get(brand, {}))
            if d is not None:
                diffs.append(d)
        if diffs:
            avg = sum(diffs) / len(diffs)
            if best_avg is None or avg < best_avg:
                best, best_avg = name, avg
    if best:
        return best
    return 'T1B' if 'T1B' in candidates else (candidates[0] if candidates else '')


def _eligible_segments(tab: dict[str, Any], brand: str = '', include_initiated: bool = False) -> list[dict[str, str]]:
    base = tab.get('base') or {}
    nps = tab.get('nps') or {}
    other_platform = _other_platform_segments(tab.get('segments') or [], brand)
    out, seen = [], set()
    for segment in tab.get('segments') or []:
        group = segment.get('group') or ''
        if segment['key'] == 'Total' or not SEGMENT_GROUP_RE.search(group):
            continue
        if not include_initiated and INITIATED_GROUP_RE.search(group):
            continue
        if COMPOSITE_SEGMENT_RE.search(segment['label']) or segment['key'] in other_platform:
            continue
        n_prev, n_curr = (base.get(segment['key']) or [None, None])[:2]
        if (n_prev or 0) < MIN_SEGMENT_BASE or (n_curr or 0) < MIN_SEGMENT_BASE:
            continue
        # 交叉表里同一人群有时放在两个分组里（如“LOW 月收入 (10K-)”和“LOW (10K-)”）：两期样本量和 NPS 全相同的只留第一个
        signature = (n_prev, n_curr, tuple(nps.get(segment['key']) or ()))
        if signature in seen:
            continue
        seen.add(signature)
        out.append({**segment, 'n_prev': n_prev, 'n_curr': n_curr})
    return _drop_overlapping_age_bins(out)


def _seg_gap(values: dict[str, list], key: str) -> float | None:
    pair = values.get(key)
    if not pair or pair[0] is None or pair[1] is None:
        return None
    return round(pair[1] - pair[0], 2)


# ---------- 1 与头部竞品的差距 ----------

def competitor_gaps(run: dict[str, Any], client: str) -> list[dict[str, Any]]:
    rows = total_rows(run)
    mine = rows.get(client, {}).get(kpi.NPS_ID)
    if not mine or mine.get('prev') is None:
        return []
    gaps = []
    for brand, by_q in rows.items():
        other = by_q.get(kpi.NPS_ID)
        if brand == client or not other or other.get('prev') is None:
            continue
        gap_prev = round(mine['prev'] - other['prev'], 2)
        gap_curr = round(mine['curr'] - other['curr'], 2)
        closer = round(abs(gap_prev) - abs(gap_curr), 2)
        if gap_prev * gap_curr < 0:
            trend = '反超' if gap_curr > 0 else '被反超'
        elif abs(closer) < GAP_FLAT_PT:
            trend = '持平'
        else:
            trend = '拉近' if closer > 0 else '扩大'
        gaps.append({'brand': brand, 'client': client, 'client_prev': mine['prev'], 'client_curr': mine['curr'],
                     'prev': other['prev'], 'curr': other['curr'], 'gap_prev': gap_prev, 'gap_curr': gap_curr,
                     'closer': closer, 'trend': trend, 'ahead': other['curr'] > mine['curr']})
    gaps.sort(key=lambda g: -g['curr'])
    for gap in gaps:
        verb = {'拉近': f"拉近 {abs(gap['closer']):.1f}pt", '扩大': f"扩大 {abs(gap['closer']):.1f}pt",
                '持平': '基本持平', '反超': '实现反超', '被反超': '被反超'}[gap['trend']]
        gap['text'] = (f"与 {gap['brand']} 的 NPS 差距由 {_signed(gap['gap_prev'])}pt 变为 {_signed(gap['gap_curr'])}pt（{verb}）")
    return gaps


def gap_summary(gaps: list[dict[str, Any]], client: str) -> str:
    """Summary 小结后面补一句：与排在前面的竞品（头部竞品）差距是拉近还是扩大。"""
    ahead = [g for g in gaps if g['ahead']] or gaps[:2]
    if not ahead:
        return ''
    return f"{client} " + '；'.join(g['text'] for g in ahead[:3])


# ---------- 2 分人群变化 ----------

def _single_first(ranked: list[Any], limit: int, segment_of: Callable[[Any], dict[str, Any]]) -> list[Any]:
    """先取单维人群（年龄、性别、收入…），不够 limit 个时再用交叉人群（性别 x 年龄）补。"""
    singles = [r for r in ranked if not _is_cross(segment_of(r))]
    crosses = [r for r in ranked if _is_cross(segment_of(r))]
    picked = singles[:limit]
    picked += crosses[:limit - len(picked)]
    order = {id(r): i for i, r in enumerate(ranked)}
    return sorted(picked, key=lambda r: order[id(r)])


def segment_changes(tab: dict[str, Any] | None, table_name: str, labels: dict[str, str], limit: int = 3, brand: str = '') -> dict[str, Any]:
    """NPS 变化最大的几个人群（方向同全体），每个人群列出同期变化最多的指标。"""
    if not tab or not tab.get('nps'):
        return {'items': [], 'note': '待补'}
    nps = tab['nps']
    total_gap = _seg_gap(nps, 'Total')
    direction = 1 if (total_gap or 0) >= 0 else -1
    table = (tab.get('metric_tables') or {}).get(table_name) or {}
    items = []
    for segment in _eligible_segments(tab, brand):
        gap = _seg_gap(nps, segment['key'])
        if gap is None:
            continue
        prev, curr = nps[segment['key']]
        drivers = []
        for qid, entry in table.items():
            g = _seg_gap(entry['values'], segment['key'])
            if g is not None and g * direction >= 3:
                drivers.append({'qid': qid, 'label': labels.get(qid) or pa._short_metric_label({'question_id': qid, 'label': entry['label']}), 'gap': g})
        drivers.sort(key=lambda d: -d['gap'] * direction)
        items.append({'segment': _segment_display(segment), 'group': segment['group'], 'key': segment['key'],
                      'prev': prev, 'curr': curr, 'gap': gap, 'n_prev': segment['n_prev'], 'n_curr': segment['n_curr'],
                      'drivers': drivers[:3], 'cross': _is_cross(segment)})
    ranked = sorted((i for i in items if i['gap'] * direction > 0), key=lambda i: -i['gap'] * direction)
    ranked = _single_first(ranked, limit, lambda i: {'group': i['group']})
    word = '提升' if direction > 0 else '下降'
    for item in ranked:
        text = f"{item['segment']}：NPS {_fmt(item['prev'])} → {_fmt(item['curr'])}（QoQ {_signed(item['gap'])}pt，n={int(item['n_curr'])}）"
        if item['drivers']:
            text += '，同期' + '、'.join(f"{d['label']}({_signed(d['gap'])})" for d in item['drivers']) + f'{word}较多'
        item['text'] = text
    note = '' if ranked else f'各人群 NPS 未见与全体同向的明显{word}'
    return {'items': ranked, 'total_gap': total_gap, 'all': items, 'note': note, 'min_base': MIN_SEGMENT_BASE}


# ---------- 3 二级指标大表 ----------

COLUMNS = (
    ('performance', '指标表现'),
    ('attribution', '归因'),
    ('segment', '调研相关数据/分人群数据'),
    ('sub_metrics', '细分指标变化'),
    ('drilldown', '下钻题'),
    ('policy', '政策'),
    ('quotes', '用户原声'),
    ('case', 'Case'),
)


def _sub_metrics(brand: str, dimension: str, rows: dict[str, dict[str, Any]], tab: dict[str, Any] | None, table_name: str) -> list[dict[str, Any]]:
    """组内全部细分题：KPI 表里同一方面的题（含持平项），加上交叉表里本期新增的题。"""
    items = []
    for qid, row in rows.items():
        if qid == kpi.NPS_ID or pa._attribution_dimension(row) != dimension:
            continue
        gap = row.get('gap')
        status = 'flat' if gap is None or abs(gap) < FLAT_GAP else ('up' if gap > 0 else 'down')
        items.append({'qid': qid, 'label': pa._clean_metric_label(row.get('label', '')), 'prev': row.get('prev'), 'curr': row.get('curr'),
                      'gap': gap, 'status': status, 'significant': bool(row.get('significant'))})
    table = ((tab or {}).get('metric_tables') or {}).get(table_name) or {}
    for qid, entry in table.items():
        if qid in rows or qid == kpi.NPS_ID:
            continue
        prev, curr = (entry['values'].get('Total') or [None, None])[:2]
        if curr is None or _metric_dimension(qid, entry['label']) != dimension:
            continue
        # 只在交叉表里的题：上期没有算本期新增，其余和 KPI 表的题一样按变化幅度判断持平 / 升 / 降
        gap = None if prev is None else round(curr - prev, 2)
        status = 'new' if prev is None else 'flat' if abs(gap) < FLAT_GAP else ('up' if gap > 0 else 'down')
        items.append({'qid': qid, 'label': entry['label'], 'prev': prev, 'curr': curr,
                      'gap': gap, 'status': status, 'significant': False})
    items.sort(key=lambda i: pa._qid_sort_key({'question_id': i['qid']}))
    return items


def _sub_metric_paragraphs(items: list[dict[str, Any]]) -> list[list[dict[str, str]]]:
    out = []
    for item in items:
        if item['status'] == 'new':
            # 交叉表里新增题的题干常是整句英文，截短免得撑高大表
            out.append(para(seg(_short(item['label'], 45), 'bold'), seg(f" {_fmt(item['curr'])}，"), seg('本期新增', 'flat')))
            continue
        tail = '，持平' if item['status'] == 'flat' else ('，显著' if item['significant'] else '')
        out.append(para(seg(item['label'], 'bold'), seg(f" {_fmt(item['curr'])}（"), seg(f"{_signed(item['gap'])}pt", _sign_style(item['gap']) if item['status'] != 'flat' else 'flat'), seg(f'{tail}）')))
    return out


def _category_segments(tab: dict[str, Any], brand: str = '') -> list[dict[str, Any]]:
    base = tab.get('base') or {}
    other_platform = _other_platform_segments(tab.get('segments') or [], brand)
    out = []
    for segment in tab.get('segments') or []:
        group = segment.get('group') or ''
        if segment['key'] == 'Total' or not CATEGORY_GROUP_RE.search(group):
            continue
        if COMPOSITE_SEGMENT_RE.search(segment['label']) or segment['key'] in other_platform:
            continue
        n_prev, n_curr = (base.get(segment['key']) or [None, None])[:2]
        if (n_prev or 0) < MIN_SEGMENT_BASE or (n_curr or 0) < MIN_SEGMENT_BASE:
            continue
        out.append({**segment, 'n_prev': n_prev, 'n_curr': n_curr})
    return out


def _segment_paragraphs(qids: list[str], sign: str, tab: dict[str, Any] | None, table_name: str, brand: str = '', dimension: str = '') -> list[list[dict[str, str]]]:
    """同一组指标按人群拆开：各人群这几题的平均变化，写“By 人群看…”，售后补发起/未发起对比，有品类时补“By 品类看…”。"""
    table = ((tab or {}).get('metric_tables') or {}).get(table_name) or {}
    if not table:
        return [para(seg('待补', 'ref'))]
    scored = []
    for segment in _eligible_segments(tab, brand):
        gaps = [_seg_gap(table[q]['values'], segment['key']) for q in qids if q in table]
        gap = _avg([g for g in gaps if g is not None])
        if gap is not None:
            scored.append((round(gap, 1), segment))
    direction = 1 if sign != 'down' else -1
    word = '提升' if direction > 0 else '下降'
    out: list[list[dict[str, str]]] = []
    if scored:
        scored.sort(key=lambda entry: -entry[0] * direction)
        lead = _single_first([(g, s) for g, s in scored if g * direction > 0], 3, lambda e: e[1])
        against = _single_first([(g, s) for g, s in reversed(scored) if g * direction < 0], 2, lambda e: e[1])
        parts = [seg('By 人群看：')]
        if lead:
            for index, (gap, segment) in enumerate(lead):
                parts += [seg('、' if index else ''), seg(_segment_display(segment)), seg(f'({_signed(gap)})', _sign_style(gap))]
            parts.append(seg(f'{word}更明显'))
        else:
            parts.append(seg(f'各人群均未见明显{word}'))
        if against:
            parts.append(seg('；'))
            for index, (gap, segment) in enumerate(against):
                parts += [seg('、' if index else ''), seg(_segment_display(segment)), seg(f'({_signed(gap)})', _sign_style(gap))]
            parts.append(seg('方向相反'))
        out.append(para(*parts))
    if dimension == '售后服务':
        init_segs = [s for s in _eligible_segments(tab, brand, include_initiated=True) if INITIATED_GROUP_RE.search(s.get('group') or '')]
        init_scored = []
        for segment in init_segs:
            gaps = [_seg_gap(table[q]['values'], segment['key']) for q in qids if q in table]
            gap = _avg([g for g in gaps if g is not None])
            if gap is not None:
                is_non_init = bool(re.search(r'未|不|\bnot\b', segment['label'], re.I))
                init_scored.append((is_non_init, '未发起售后人群' if is_non_init else '已发起售后人群', round(gap, 1)))
        if init_scored:
            init_scored.sort(key=lambda x: x[0])
            parts = [seg('分是否发起售后看：')]
            for index, (_, label, gap) in enumerate(init_scored):
                parts += [seg('、' if index else ''), seg(label), seg(f'({_signed(gap)})', _sign_style(gap))]
            out.append(para(*parts))
    cat_scored = []
    for segment in _category_segments(tab, brand):
        gaps = [_seg_gap(table[q]['values'], segment['key']) for q in qids if q in table]
        gap = _avg([g for g in gaps if g is not None])
        if gap is not None and gap * direction > 0:
            cat_scored.append((round(gap, 1), segment))
    if cat_scored:
        cat_scored.sort(key=lambda entry: -entry[0] * direction)
        parts = [seg('By 品类看：')]
        for index, (gap, segment) in enumerate(cat_scored[:3]):
            parts += [seg('、' if index else ''), seg(str(segment['label']).strip()), seg(f'({_signed(gap)})', _sign_style(gap))]
        parts.append(seg(f'{word}更明显'))
        out.append(para(*parts))
    return out or [para(seg('NA', 'ref'))]


def _drill_paragraphs(dimension: str, sign: str, tab: dict[str, Any] | None) -> tuple[list[list[dict[str, str]]], list[dict[str, Any]]]:
    drills = [d for d in (tab or {}).get('drilldowns') or [] if drill_dimension(d) == dimension]
    if not tab:
        return [para(seg('待补', 'ref'))], []
    if not drills:
        return [para(seg('NA', 'ref'))], []
    # 同一题有旧题型（两期可比）和新题型（矩阵题）时，优先用两期可比的
    by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    for drill in drills:
        key = ((drill['topic_zh'] or drill['topic_en']).lower(), drill['polarity'], drill.get('initiated', ''))
        comparable = any(i['prev'] is not None and i['curr'] is not None for i in drill['items'])
        current = by_key.get(key)
        if current is None or (comparable and not current.get('_comparable')):
            by_key[key] = {**drill, '_comparable': comparable}
    out, used = [], []
    # 上升组先看正面原因，下降组先看负面原因
    order = ('positive', 'negative') if sign == 'up' else ('negative', 'positive')
    row_dir = 1 if sign == 'up' else (-1 if sign == 'down' else 0)
    for polarity in order:
        for (_, pol, _), drill in by_key.items():
            if pol != polarity:
                continue
            used.append(drill)
            init_tag = f"（{'已发起售后' if drill.get('initiated') == '发起' else '未发起售后'}）" if drill.get('initiated') else ''
            name = f"{drill['topic_zh'] or drill['topic_en']}{'正面' if pol == 'positive' else '负面'}原因{init_tag}"
            base = f"，n={int(drill['n_curr'])}" if drill.get('n_curr') else ''
            if drill['_comparable']:
                changes = [i for i in drill['items'] if i['prev'] is not None and i['curr'] is not None]
                good = 1 if pol == 'positive' else -1
                if row_dir:
                    same_dir = [i for i in changes if (i['curr'] - i['prev']) * good * row_dir > 0]
                    if same_dir:
                        same_dir.sort(key=lambda i: -(i['curr'] - i['prev']) * good * row_dir)
                        picked_items = same_dir[:3]
                    else:
                        changes.sort(key=lambda i: -abs(i['curr'] - i['prev']))
                        picked_items = changes[:3]
                else:
                    changes.sort(key=lambda i: -abs(i['curr'] - i['prev']))
                    picked_items = changes[:3]
                parts = [seg(f"{name}（{drill['qid']}{base}）：", 'bold')]
                for index, item in enumerate(picked_items):
                    gap = round(item['curr'] - item['prev'], 1)
                    # 负面原因提及率上升是变差，着红色
                    style = _sign_style(gap if pol == 'positive' else -gap)
                    parts += [seg('；' if index else ''), seg(f"{_short(item['label'])} {_fmt(item['prev'])}%→{_fmt(item['curr'])}%"), seg(f'({_signed(gap)})', style)]
                out.append(para(*parts))
            else:
                top = sorted((i for i in drill['items'] if i['curr'] is not None), key=lambda i: -i['curr'])[:3]
                parts = [seg(f"{name}（{drill['qid']}，本期新题{base}）：", 'bold')]
                for index, item in enumerate(top):
                    parts += [seg('；' if index else ''), seg(f"{_short(item['label'])} {_fmt(item['curr'])}%")]
                out.append(para(*parts))
    return out, used


def _short(label: str, limit: int = 70) -> str:
    label = re.sub(r'\s+', ' ', str(label or '')).strip()
    label = re.sub(r'\s*[\(（]e\.g\.[^)）]*[\)）]', '', label)
    return label if len(label) <= limit else label[:limit - 1] + '…'


def _policy_paragraphs(line: dict[str, Any]) -> list[list[dict[str, str]]]:
    out, seen = [], set()
    for card in line.get('cards') or []:
        if card.get('source_tier') not in {'A', 'B'} or card.get('role') == 'contradict' or not card.get('key_fact'):
            continue
        if card.get('url') in seen:
            continue
        seen.add(card.get('url'))
        date = str(card.get('published_at') or '')[:10]
        note = '，待复核' if card.get('role') == 'review' else ''
        out.append(para(seg(f'{date} ' if date else '', 'bold'), seg(card['key_fact'].rstrip('。；; ')),
                        seg(' '), seg(f'官方{note}', 'link', card.get('url') or '')))
    if not out:
        out.append(para(seg('待补', 'ref')))
    return out


def _attribution_paragraphs(line: dict[str, Any]) -> list[list[dict[str, str]]]:
    claim = str(line.get('claim') or '').strip()
    paragraphs = [para(seg(claim or '暂缺可核对的解释材料，具体原因待核实'))]
    for ref in line.get('refs') or []:
        sources = [s for s in ref.get('sources') or [] if not str(s.get('tag', '')).startswith('官方')]
        if not sources:
            continue
        parts = [seg(('相反证据：' if ref.get('opposite') and not str(ref.get('text', '')).startswith('相反证据') else '') + str(ref.get('text') or ''), 'ref')]
        for source in sources:
            parts += [seg(' ', 'ref'), seg(source.get('tag') or '链接', 'link', source.get('url') or '')]
        paragraphs.append(para(*parts))
    return paragraphs


def _quote_paragraphs(line: dict[str, Any], picked: list[dict[str, Any]], has_verbatims: bool = False, summary: str = '') -> list[list[dict[str, str]]]:
    out = []
    if summary:
        out.append(para(seg(summary)))
    for ref in line.get('refs') or []:
        if not ref.get('sources') and '——' in str(ref.get('text') or ''):
            out.append(para(seg(str(ref['text']))))   # 研究员手工粘贴的原声
    for item in picked:
        out.append(para(seg(verbatim_reader.quote_text(item))))
    if not out:
        out.append(para(seg('NA' if has_verbatims else '待补', 'ref')))
    return out


def _performance_paragraphs(line: dict[str, Any]) -> list[list[dict[str, str]]]:
    items = line.get('items') or []
    sign = line.get('sign') or 'flat'
    word = {'up': '上升', 'down': '下降', 'flat': '持平'}[sign]
    head = [seg(f"{'[+]' if sign == 'up' else '[-]' if sign == 'down' else '[=]'} ", sign), seg(f"{line.get('dimension')}{word}", 'bold')]
    if line.get('horizon') == 'long':
        head.append(seg(f"（长线 {line.get('period') or ''}）", 'ref'))
    out = [para(*head)]
    for item in items:
        sig = '，显著' if item.get('significant') else ''
        out.append(para(seg(f"{item.get('label')} {_fmt(item.get('prev'))}→{_fmt(item.get('curr'))}（"),
                        seg(f"{_signed(item.get('gap'))}pt", _sign_style(item.get('gap'))), seg(f'{sig}）')))
    return out


def _case_paragraphs(brand: str, dimension: str, competitors: list[str]) -> list[list[dict[str, str]]]:
    return [para(seg('待补', 'ref'))]


def platform_rows(brief: dict[str, Any], *, rows: dict[str, dict[str, Any]], tab: dict[str, Any] | None, table_name: str,
                  verbatims: dict[str, Any] | None, competitors: list[str], used_quotes: set[str]) -> list[dict[str, Any]]:
    brand = brief['platform']
    out = []
    has_verbatims = bool((verbatims or {}).get('items'))
    lines = [line for line in brief.get('rich') or [] if isinstance(line, dict) and line.get('kind') == 'group']
    if any(line.get('horizon') == 'current' for line in lines):
        # 大表按季度看；长线组只在本期没有同方面的组时补上
        current_dims = {(l.get('dimension'), l.get('sign')) for l in lines if l.get('horizon') == 'current'}
        lines = [l for l in lines if l.get('horizon') == 'current' or (l.get('dimension'), l.get('sign')) not in current_dims]
    for line in lines:
        dimension = line.get('dimension') or '其他'
        sign = line.get('sign') or 'flat'
        qids = [item['question_id'] for item in line.get('items') or []]
        sub = _sub_metrics(brand, dimension, rows, tab, table_name)
        drill_paras, drills = _drill_paragraphs(dimension, sign, tab)
        picked = verbatim_reader.pick(verbatims, brand, dimension, sign, used=used_quotes)
        out.append({
            'group_id': line.get('group_id'), 'platform': brand, 'dimension': dimension, 'sign': sign,
            'horizon': line.get('horizon') or 'current', 'qids': qids,
            'columns': {
                'performance': _performance_paragraphs(line),
                'attribution': _attribution_paragraphs(line),
                'segment': _segment_paragraphs(qids, sign, tab, table_name, brand, dimension=dimension),
                'sub_metrics': _sub_metric_paragraphs(sub) or [para(seg('NA', 'ref'))],
                'drilldown': drill_paras,
                'policy': _policy_paragraphs(line),
                'quotes': _quote_paragraphs(line, picked, has_verbatims),
                'case': _case_paragraphs(brand, dimension, competitors),
            },
            'sub_metric_items': sub,
            'drilldown_qids': [d['qid'] for d in drills],
            'verbatims': picked,
            'quote_summary': '',
            # 研究员手工粘贴的原声：原声补译文后重写这一格时要保留
            'quote_refs': [ref for ref in line.get('refs') or [] if not ref.get('sources') and '——' in str(ref.get('text') or '')],
            'has_verbatims': has_verbatims,
        })
    return out


# ---------- 4 专题 ----------

def _dimension_level(rows: dict[str, dict[str, Any]], dimension: str, qids: set[str] | None = None) -> tuple[float | None, float | None, list[str]]:
    picked = [r for q, r in rows.items() if q != kpi.NPS_ID and pa._attribution_dimension(r) == dimension and (qids is None or q in qids)]
    return _avg([r.get('curr') for r in picked]), _avg([r.get('prev') for r in picked]), [r['question_id'] for r in picked]


def _dimension_gaps(rows: dict[str, dict[str, dict[str, Any]]], client: str, dimension: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    brands = list(rows)
    qid_sets = [{q for q, r in rows[b].items() if q != kpi.NPS_ID and pa._attribution_dimension(r) == dimension} for b in brands]
    common = set.intersection(*qid_sets) if qid_sets and all(qid_sets) else None
    static = []
    for brand in brands:
        curr, prev, qids = _dimension_level(rows[brand], dimension, common or None)
        if curr is None:
            continue
        static.append({'brand': brand, 'curr': round(curr, 1), 'prev': None if prev is None else round(prev, 1),
                       'gap': None if prev is None else round(curr - prev, 1), 'qids': qids})
    static.sort(key=lambda s: -s['curr'])
    for rank, entry in enumerate(static, 1):
        entry['rank'] = rank
    mine = next((s for s in static if s['brand'] == client), None)
    gaps = []
    if mine:
        for entry in static:
            if entry['brand'] == client or entry['prev'] is None or mine['prev'] is None:
                continue
            gap_curr, gap_prev = round(mine['curr'] - entry['curr'], 1), round(mine['prev'] - entry['prev'], 1)
            closer = round(abs(gap_prev) - abs(gap_curr), 1)
            trend = '拉近' if closer >= GAP_FLAT_PT else '扩大' if closer <= -GAP_FLAT_PT else '持平'
            gaps.append({'brand': entry['brand'], 'gap_curr': gap_curr, 'gap_prev': gap_prev, 'closer': closer, 'trend': trend,
                         'text': f"与 {entry['brand']} 差 {_signed(gap_curr)}pt（上期 {_signed(gap_prev)}pt，{'基本持平' if trend == '持平' else f'{trend} {abs(closer):.1f}pt'}）"})
    summary = ''
    if mine:
        summary = f"{client} {dimension}相关指标均值 {mine['curr']:.1f}，在 {len(static)} 个平台中排第 {mine['rank']}"
        if mine['gap'] is not None:
            summary += f"，本期 {_signed(mine['gap'])}pt"
    return static, gaps, summary


def topic_analysis(dimension: str, run: dict[str, Any], client: str, tabbook: dict[str, Any] | None, country_code: str) -> dict[str, Any]:
    rows = total_rows(run)
    brands = list(rows)
    static, gaps, summary = _dimension_gaps(rows, client, dimension)
    # 下钻题横向对比：每个平台同一道负面 / 正面题本期提及率
    drill_compare = []
    for polarity in ('negative', 'positive'):
        table: dict[str, dict[str, float]] = defaultdict(dict)
        title = ''
        for brand in brands:
            tab = _tab_brand(tabbook, brand)
            for drill in (tab or {}).get('drilldowns') or []:
                if drill_dimension(drill) != dimension or drill['polarity'] != polarity:
                    continue
                title = title or f"{drill['topic_zh'] or drill['topic_en']}{'正面' if polarity == 'positive' else '负面'}原因（{drill['qid']}）"
                for item in drill['items']:
                    if item['curr'] is not None:
                        table[_short(item['label'], 90)].setdefault(brand, item['curr'])
                break
        if table:
            drill_compare.append({'title': title, 'brands': brands, 'rows': [{'label': label, 'values': values} for label, values in table.items()]})
    rules = TOPIC_RULES.get(dimension) or ['相关平台规则']
    return {
        'dimension': dimension, 'static': static, 'gaps': gaps, 'summary': summary,
        'trend': [{'brand': s['brand'], 'gap': s['gap']} for s in static if s['gap'] is not None],
        'drill_compare': drill_compare,
        'rules': {'rows': rules, 'brands': brands},
        'rules_prompt': rules_prompt(dimension, brands, rules, country_code, run),
        'social_prompt': social_prompt(dimension, brands, country_code, run),
    }


def _country_label(run: dict[str, Any], country_code: str) -> str:
    return str(run.get('country_label') or country_code).strip()


def official_sources(brand: str, country_code: str) -> list[str]:
    code = (country_code or '').lower()
    tld = COUNTRY_TLD.get(code, 'com')
    cc = 'mx' if code == 'mx' else ('br' if code == 'br' else code[:2] or 'us')
    templates = OFFICIAL_SOURCES.get(kpi.canonical_brand(brand)) or [f'{brand} 官方帮助中心与卖家中心公告']
    return [t.format(tld=tld, cc=cc) for t in templates]


def rules_prompt(dimension: str, brands: list[str], rules: list[str], country_code: str, run: dict[str, Any]) -> str:
    country = _country_label(run, country_code)
    period = f"{run.get('field_start') or ''} 至 {run.get('field_end') or ''}".strip(' 至')
    lines = [
        f'请做一份 desk research：{country}市场各电商平台在「{dimension}」方面的现行规则对比。',
        f"平台：{'、'.join(brands)}。" + (f'重点关注 {period} 前后生效或调整的规则。' if period else ''),
        '只用平台官方页面（卖家中心公告、帮助中心、官方新闻稿）作为依据，每条写明生效或发布日期和原文链接；查不到的格子写“未查到”，不要推测。',
        '需要对比的规则：' + '；'.join(rules) + '。',
        '各平台可优先查的官方页面：',
    ]
    for brand in brands:
        lines.append(f"- {brand}：{'；'.join(official_sources(brand, country_code))}")
    lines.append('输出一张 Markdown 表：第一列是规则，其余每列一个平台；表后按平台列出引用的链接和日期。')
    return '\n'.join(lines)


def social_prompt(dimension: str, brands: list[str], country_code: str, run: dict[str, Any]) -> str:
    country = _country_label(run, country_code)
    period = f"{run.get('field_start') or ''} 至 {run.get('field_end') or ''}".strip(' 至')
    return '\n'.join([
        f'请在 Reddit、X（Twitter）、YouTube 评论区和{country}本地论坛里，查找消费者对 {"、".join(brands)} 在「{dimension}」方面的讨论。',
        (f'时间范围：{period}。' if period else '时间范围：最近 3 个月。') + '只收消费者本人的经历，不收商家广告、媒体文章和带货内容。',
        '每个平台挑 2–3 条最有代表性的原话（正面、负面都要），保留原文，附中文翻译、发帖日期和链接；找不到的平台写“未找到”。',
        '输出：按平台分组的列表，每条一行：“原文（中文翻译）——来源，日期，链接”。',
    ])


def choose_topics(briefs: list[dict[str, Any]], client: str, requested: list[str] | None = None, limit: int = 3) -> list[str]:
    topics = [t for t in requested or [] if t]
    scored: dict[str, float] = {}
    for brief in briefs:
        if brief['platform'] != client:
            continue
        for line in brief.get('rich') or []:
            if isinstance(line, dict) and line.get('kind') == 'group' and line.get('horizon') == 'current':
                gaps = [abs(i.get('gap') or 0) for i in line.get('items') or []]
                if gaps:
                    scored[line['dimension']] = max(scored.get(line['dimension'], 0), max(gaps))
    for dimension, _ in sorted(scored.items(), key=lambda entry: -entry[1]):
        if dimension not in topics and dimension != '其他':
            topics.append(dimension)
    return topics[:max(limit, len(requested or []))]


# ---------- 5 人群结构 ----------

def decompose_nps(tab: dict[str, Any]) -> list[dict[str, Any]]:
    """Kitagawa 分解。两期都须覆盖全体，且按各组 base 可还原总 NPS。"""
    import math
    base = tab.get('base') or {}
    scores = tab.get('nps') or {}
    def valid(pair, low, high):
        return (isinstance(pair, (tuple, list)) and len(pair) >= 2
                and all(isinstance(v, (int, float)) and math.isfinite(v) and low <= v <= high for v in pair[:2]))

    total = base.get('Total')
    overall = scores.get('Total')
    if not valid(total, 1, math.inf) or not valid(overall, -100, 100):
        return []
    groups = {}
    for segment in tab.get('segments') or []:
        group = segment.get('group') or ''
        if (segment['key'] != 'Total' and not _is_cross(segment)
                and re.search(r'年龄|性别|新老|用户类型|Age|Gender|User Type', group, re.I)):
            groups.setdefault(group, []).append(segment['key'])
    parts = []
    for group, keys in groups.items():
        if len(set(keys)) != len(keys) or len(keys) < 2:
            continue
        if any(not valid(base.get(k), MIN_SEGMENT_BASE, math.inf)
               or not valid(scores.get(k), -100, 100) for k in keys):
            continue
        if any(abs(sum(base[k][t] for k in keys) - total[t]) > 1e-6 for t in (0, 1)):
            continue
        weights = {k: [base[k][t] / total[t] for t in (0, 1)] for k in keys}
        if any(abs(sum(weights[k][t] * scores[k][t] for k in keys) - overall[t]) > 0.11 for t in (0, 1)):
            continue
        mix = sum((weights[k][1] - weights[k][0]) * sum(scores[k][:2]) / 2 for k in keys)
        within = sum((scores[k][1] - scores[k][0]) * sum(weights[k]) / 2 for k in keys)
        residual = overall[1] - overall[0] - mix - within
        parts.append(dict(group=group, mix=round(mix, 3), within=round(within, 3),
                          residual=round(residual, 3), change=round(overall[1] - overall[0], 3)))
    return parts




def structure_summary(tabbook: dict[str, Any] | None) -> list[dict[str, Any]]:
    out = []
    for brand, tab in ((tabbook or {}).get('brands') or {}).items():
        base = tab.get('base') or {}
        n_prev, n_curr = (base.get('Total') or [None, None])[:2]
        if not n_prev or not n_curr:
            continue
        rows = []
        other_platform = _other_platform_segments(tab.get('segments') or [], brand)
        for segment in tab.get('segments') or []:
            group = segment.get('group') or ''
            if segment['key'] == 'Total' or not SEGMENT_GROUP_RE.search(group) or INITIATED_GROUP_RE.search(group) or COMPOSITE_SEGMENT_RE.search(segment['label']):
                continue
            if _is_cross(segment) or segment['key'] in other_platform:
                continue
            a, b = (base.get(segment['key']) or [None, None])[:2]
            if not a or not b:
                continue
            share_prev, share_curr = a / n_prev * 100, b / n_curr * 100
            rows.append({'segment': _segment_display(segment), 'group': group, 'label': segment['label'],
                         'share_prev': round(share_prev, 1), 'share_curr': round(share_curr, 1), 'shift': round(share_curr - share_prev, 1)})
        rows = _drop_overlapping_age_bins(rows)
        if not rows:
            continue
        moved = sorted((r for r in rows if abs(r['shift']) > STRUCTURE_STABLE_PT), key=lambda r: -abs(r['shift']))
        if moved:
            text = f"{brand}（n={int(n_prev)}→{int(n_curr)}）：" + '、'.join(f"{r['segment']}占比 {r['share_prev']:.0f}%→{r['share_curr']:.0f}%" for r in moved[:4]) + '，变化超过 ±5pt，解读分人群和整体变化时需注意'
        else:
            text = f"{brand}（n={int(n_prev)}→{int(n_curr)}）：各人群占比变化均在 ±5pt 以内，结构稳定"
        effects = decompose_nps(tab)
        if effects:
            text += '。NPS 变化分解（各维度独立计算）' + '；'.join(
                f"按{r['group']}看，样本构成变化 {_signed(r['mix'])}pt，组内评分变化 {_signed(r['within'])}pt"
                + (f"，舍入差 {_signed(r['residual'])}pt" if abs(r['residual']) >= .05 else '')
                for r in effects)
        out.append({'brand': brand, 'decomposition': effects, 'n_prev': n_prev, 'n_curr': n_curr, 'rows': rows, 'moved': moved, 'stable': not moved, 'text': text})
    return out


# ---------- 汇总 ----------

def _needs_zh(label: str) -> bool:
    return bool(re.search(r'[A-Za-z]{3,}', label or '')) and not re.search(r'[一-鿿]', label or '')


def localize_tabbook(tabbook: dict[str, Any] | None, brands: list[str], translate: Callable | None,
                     cache_path: Path | None = None) -> tuple[dict[str, Any] | None, int]:
    """交叉表里的下钻题选项、新增题题干多是英文：同一份问卷各平台一样，每条只译一次并存进 cache_path，
    之后各国各期直接用。没有模型时只用已有的译文。返回（替换成中文后的交叉表副本, 仍是英文的条数）。"""
    if not tabbook:
        return tabbook, 0
    picked = {kpi.canonical_brand(b) for b in brands}
    selected = {b: t for b, t in (tabbook.get('brands') or {}).items() if kpi.canonical_brand(b) in picked}
    labels: set[str] = set()
    for tab in selected.values():
        for drill in tab.get('drilldowns') or []:
            labels.update(i['label'] for i in drill['items'] if _needs_zh(i['label']))
        for table in (tab.get('metric_tables') or {}).values():
            labels.update(e['label'] for e in table.values() if _needs_zh(e['label']))
    cache = load_json(cache_path) or {}
    pending = sorted(label for label in labels if label not in cache)
    if pending and translate is not None:
        done = verbatim_reader.translate_texts(
            pending, translate, batch_size=40,
            system='你是市场研究公司的问卷翻译，把电商问卷的题干和选项译成简洁、自然的简体中文。只返回 JSON。',
            rules=['逐条翻译，意思忠实、尽量简短（选项不超过 30 个字）；[platform]、[Platform] 译成“平台”；品牌名保留原文。'],
        )
        for index, zh in done.items():
            cache[pending[index]] = zh
        if done and cache_path:
            try:
                Path(cache_path).parent.mkdir(parents=True, exist_ok=True)
                Path(cache_path).write_text(json.dumps(cache, ensure_ascii=False, indent=0), encoding='utf-8')
            except OSError:
                pass
    if not cache:
        return tabbook, len(labels)

    def zh(label: str) -> str:
        return cache.get(label, label)

    out_brands = dict(tabbook.get('brands') or {})
    for brand, tab in selected.items():
        out_brands[brand] = {
            **tab,
            'drilldowns': [{**d, 'items': [{**i, 'label': zh(i['label'])} for i in d['items']]} for d in tab.get('drilldowns') or []],
            'metric_tables': {name: {q: {**e, 'label': zh(e['label'])} for q, e in table.items()}
                              for name, table in (tab.get('metric_tables') or {}).items()},
        }
    return {**tabbook, 'brands': out_brands}, sum(1 for label in labels if label not in cache)


def build(run: dict[str, Any], briefs: list[dict[str, Any]], *, tabbook: dict[str, Any] | None = None,
          verbatims: dict[str, Any] | None = None, translate: Callable | None = None,
          label_cache: Path | None = None) -> dict[str, Any]:
    country_code = str(run.get('country_code') or '').strip()
    rows = total_rows(run)
    brands = [b['platform'] for b in briefs] or list(rows)
    client = client_brand(brands or list(rows))
    tabbook, untranslated = localize_tabbook(tabbook, brands, translate, label_cache)
    warnings = []
    platforms = []
    used_quotes: set[str] = set()
    mismatched = []
    unified_table = _pick_unified_metric_table(tabbook, brands, rows)
    for brief in briefs:
        brand = brief['platform']
        tab = _tab_brand(tabbook, brand)
        tables = (tab or {}).get('metric_tables') or {}
        if unified_table and unified_table in tables:
            table_name, diff = unified_table, _table_diff(tables[unified_table], rows.get(brand, {}))
        else:
            table_name, diff = pick_metric_table(tab, rows.get(brand, {}))
        if tabbook and not tab:
            warnings.append(f'交叉表里没有 {brand} 的平台表，{brand} 的分人群、下钻题待补')
        elif diff is not None and diff > 1.0:
            mismatched.append(f'{brand} {diff:.1f}pt')
        labels = {q: pa._short_metric_label(r) for q, r in rows.get(brand, {}).items()}
        competitors = [b for b in brands if b != brand]
        platforms.append({
            'platform': brand, 'is_client': brand == client, 'metric_table': table_name, 'table_diff': diff,
            'nps': rows.get(brand, {}).get(kpi.NPS_ID),
            'segment_changes': segment_changes(tab, table_name, labels, brand=brand),
            'rows': platform_rows(brief, rows=rows.get(brand, {}), tab=tab, table_name=table_name, verbatims=verbatims,
                                  competitors=competitors if brand == client else [client], used_quotes=used_quotes),
        })
    if mismatched:
        warnings.append('交叉表全体人群本期值与 KPI 表平均相差超过 1pt（' + '、'.join(mismatched)
                        + '），可能不是同一版数据或口径不同，分人群和下钻数据请核对后使用')
    if untranslated:
        warnings.append(f'交叉表里有 {untranslated} 条英文的下钻选项或题干还没有译文（模型未配置或调用失败），大表里先保留英文')
    # 客户平台每个维度行补上与本期头部竞品（最多前 2 个）的维度级差距
    client_plat = next((p for p in platforms if p.get('is_client')), None)
    if client_plat and client_plat.get('rows'):
        total_nps = {b: (rows.get(b, {}).get(kpi.NPS_ID) or {}).get('curr') for b in brands}
        client_nps = total_nps.get(client)
        ahead_brands = sorted(
            [b for b in brands if b != client and total_nps.get(b) is not None and (client_nps is None or total_nps[b] > client_nps)],
            key=lambda b: -total_nps[b],
        )[:2]
        if ahead_brands:
            for row in client_plat['rows']:
                _, dim_gaps, _ = _dimension_gaps(rows, client, row['dimension'])
                gap_by_brand = {g['brand']: g for g in dim_gaps}
                matched = [gap_by_brand[b] for b in ahead_brands if b in gap_by_brand]
                if matched:
                    parts = []
                    for g in matched:
                        verb = '基本持平' if g['trend'] == '持平' else f"{g['trend']} {abs(g['closer']):.1f}pt"
                        parts.append(f"VS {g['brand']} 差距由 {_signed(g['gap_prev'])}pt 变为 {_signed(g['gap_curr'])}pt（{verb}）")
                    row['columns']['attribution'].append(para(seg('与竞品差距：' + '；'.join(parts), 'ref')))
    picked = [q for p in platforms for r in p['rows'] for q in r['verbatims']]
    has_verbatims = bool((verbatims or {}).get('items'))
    if picked and translate is not None:
        verbatim_reader.translate(picked, translate)
    summary_targets = []
    summary_reqs = []
    for platform in platforms:
        for row in platform['rows']:
            if row['verbatims']:
                idx = len(summary_targets)
                summary_targets.append(row)
                summary_reqs.append({'id': idx, 'platform': platform['platform'], 'dimension': row['dimension'],
                                     'sign': row['sign'], 'quotes': [q['text'] for q in row['verbatims']]})
    if summary_reqs and translate is not None:
        summaries = verbatim_reader.summarize_rows(summary_reqs, translate)
        for idx, summary_text in summaries.items():
            if 0 <= idx < len(summary_targets):
                summary_targets[idx]['quote_summary'] = summary_text
    for row in summary_targets:
        row['columns']['quotes'] = _quote_paragraphs(
            {'refs': row.get('quote_refs') or []}, row['verbatims'], has_verbatims, summary=row.get('quote_summary', ''),
        )
    gaps = competitor_gaps(run, client)
    topics = [topic_analysis(d, run, client, tabbook, country_code) for d in choose_topics(briefs, client, run.get('deep_dive_topics'))]
    return {
        'country_code': country_code, 'country_label': _country_label(run, country_code), 'client': client,
        'competitor_gaps': gaps, 'gap_summary': gap_summary(gaps, client),
        'platforms': platforms, 'topics': topics, 'structure': structure_summary(tabbook),
        'columns': [{'key': k, 'label': v} for k, v in COLUMNS],
        'sources': {'tabbook': (tabbook or {}).get('source', ''), 'verbatims': (verbatims or {}).get('source', ''),
                    'tabbook_waves': (tabbook or {}).get('waves') or []},
        'warnings': warnings,
    }


def _edited_claim(line: dict[str, Any]) -> str:
    """CS 在网页上改过的归因句：导出时 segments 里“：”后面那一段就是改后的句子。"""
    for segment in line.get('segments') or []:
        text = str(segment.get('text') or '')
        if not segment.get('style') and text.startswith('：'):
            return text[1:].strip()
    return str(line.get('claim') or '')


def _manual_row(line: dict[str, Any], platform: str, index: int) -> dict[str, Any]:
    """网页上「补充一条归因」写的组：大表里也加一行，指标和归因句照抄，其余列写 NA。"""
    metrics = next((str(s.get('text') or '') for s in line.get('segments') or [] if s.get('style') == 'bold'), '')
    sign_text = next((str(s.get('text') or '') for s in line.get('segments') or [] if s.get('style') in ('up', 'down', 'flat')), '')
    sign = 'up' if '+' in sign_text else ('down' if '-' in sign_text else 'flat')
    columns = {key: [para(seg('NA', 'ref'))] for key, _ in COLUMNS}
    columns['performance'] = [para(seg(metrics or '人工补充', 'bold'))]
    columns['attribution'] = [para(seg(_edited_claim(line) or '人工补充'))]
    return {'group_id': f'manual-{index}', 'platform': platform, 'dimension': '人工补充', 'sign': sign,
            'horizon': 'current', 'qids': [], 'manual': True, 'columns': columns}


def sync_edits(deep: dict[str, Any] | None, briefs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """导出编辑稿时，大表跟着网页上的稿走：改过的归因句同步、删掉的组去掉、补写的组加一行。"""
    if not deep:
        return deep
    groups = [line for brief in briefs for line in brief.get('rich') or []
              if isinstance(line, dict) and line.get('kind') == 'group']
    generated = [line for line in groups if not line.get('added')]
    lines = {line.get('group_id'): line for line in generated if line.get('group_id')}
    has_ids = any(row.get('group_id') for platform in deep.get('platforms') or [] for row in platform.get('rows') or [])
    if not has_ids or any(not line.get('group_id') for line in generated):
        return deep   # 旧结构（没有组编号）对不上，原样导出；有编号却一组不剩，是用户删光了，照删
    added_by_platform: dict[str, list[dict[str, Any]]] = {}
    for brief in briefs:
        for line in brief.get('rich') or []:
            if isinstance(line, dict) and line.get('kind') == 'group' and line.get('added'):
                added_by_platform.setdefault(str(brief.get('platform') or ''), []).append(line)
    platforms = []
    manual_index = 0
    for platform in deep.get('platforms') or []:
        rows = []
        for row in platform.get('rows') or []:
            line = lines.get(row.get('group_id'))
            if line is None:
                continue
            claim = _edited_claim(line)
            columns = dict(row['columns'])
            attribution = [list(p) for p in columns.get('attribution') or []]
            if attribution:
                attribution[0] = para(seg(claim or '暂缺可核对的解释材料，具体原因待核实'))
            columns['attribution'] = attribution
            rows.append({**row, 'columns': columns})
        for line in added_by_platform.get(str(platform.get('platform') or ''), []):
            manual_index += 1
            rows.append(_manual_row(line, str(platform.get('platform') or ''), manual_index))
        platforms.append({**platform, 'rows': rows})
    return {**deep, 'platforms': platforms}


# ---------- 复制到飞书：HTML 表格 ----------

_HTML_STYLE = {
    'bold': 'font-weight:bold', 'up': 'color:#16A34A;font-weight:bold', 'down': 'color:#DC2626;font-weight:bold',
    'flat': 'font-weight:bold', 'ref': 'color:#667085;font-style:italic', 'link': 'color:#2563EB;font-style:italic',
    'title': 'color:#1D4ED8;font-weight:bold;text-decoration:underline',
}


def _html_paragraphs(paragraphs: list[list[dict[str, str]]]) -> str:
    out = []
    for paragraph in paragraphs or []:
        runs = []
        for s in paragraph:
            text = html.escape(str(s.get('text') or ''))
            style = _HTML_STYLE.get(s.get('style') or '', '')
            if s.get('url', '').startswith(('http://', 'https://')):
                runs.append(f'<a href="{html.escape(s["url"])}" style="{style}">{text}</a>')
            else:
                runs.append(f'<span style="{style}">{text}</span>' if style else text)
        out.append('<p style="margin:0 0 4px 0">' + ''.join(runs) + '</p>')
    return ''.join(out)


def _html_table(headers: list[str], rows: list[list[str]]) -> str:
    th = ''.join(f'<th style="border:1px solid #D0D5DD;background:#F2F4F7;padding:4px;vertical-align:top">{html.escape(h)}</th>' for h in headers)
    body = ''.join('<tr>' + ''.join(f'<td style="border:1px solid #D0D5DD;padding:4px;vertical-align:top">{cell}</td>' for cell in row) + '</tr>' for row in rows)
    return f'<table style="border-collapse:collapse">{"<tr>" + th + "</tr>"}{body}</table>'


def to_html(deep: dict[str, Any] | None, *, sections: tuple[str, ...] = ('gaps', 'segments', 'client', 'competitors', 'topics', 'structure')) -> str:
    """飞书文档粘贴 HTML 表格会保留表格、颜色和链接。"""
    if not deep:
        return ''
    label = deep.get('country_label') or deep.get('country_code') or ''
    parts = []
    if 'gaps' in sections and deep.get('gap_summary'):
        parts.append(f'<p><b>与头部竞品差距：</b>{html.escape(deep["gap_summary"])}</p>')
    client_platforms = [p for p in deep.get('platforms') or [] if p.get('is_client')]
    other_platforms = [p for p in deep.get('platforms') or [] if not p.get('is_client')]
    headers = ['平台'] + [c['label'] for c in deep.get('columns') or []]
    for key, group, title in (('client', client_platforms, '详细归因'), ('competitors', other_platforms, '竞品详细归因')):
        if key not in sections:
            continue
        for platform in group:
            if 'segments' in sections and platform['segment_changes'].get('items'):
                parts.append(f'<h3>{html.escape(label)} {html.escape(platform["platform"])} 分人群变化</h3>')
                parts.append('<ul>' + ''.join(f'<li>{html.escape(i["text"])}</li>' for i in platform['segment_changes']['items']) + '</ul>')
            if not platform.get('rows'):
                continue
            parts.append(f'<h3>{html.escape(label)} {html.escape(platform["platform"])} {title}</h3>')
            parts.append(_html_table(headers, [[html.escape(platform['platform'])] + [_html_paragraphs(row['columns'].get(c['key'])) for c in deep['columns']] for row in platform['rows']]))
    if 'topics' in sections:
        for topic in deep.get('topics') or []:
            parts.append(f'<h3>{html.escape(label)} 专题：{html.escape(topic["dimension"])}</h3>')
            if topic.get('summary'):
                parts.append(f'<p><b>静态问题分析：</b>{html.escape(topic["summary"])}'
                             + (('；' + '；'.join(html.escape(g['text']) for g in topic.get('gaps') or [])) if topic.get('gaps') else '')
                             + '</p>')
            if topic.get('static'):
                parts.append(_html_table(['排名', '平台', '本期均值', '上期均值', '变化 pt'],
                                         [[str(s['rank']), html.escape(s['brand']), _fmt(s['curr']), _fmt(s['prev']), _signed(s['gap'])] for s in topic['static']]))
            trend = '；'.join(f"{t['brand']} {_signed(t['gap'])}pt" for t in topic.get('trend') or [])
            if trend:
                parts.append(f'<p><b>动态趋势分析：</b>{html.escape(trend)}</p>')
            for compare in topic.get('drill_compare') or []:
                parts.append(f'<p><b>{html.escape(compare["title"])}（本期提及率 %）</b></p>')
                cbrands = compare.get('brands') or []
                parts.append(_html_table(['原因'] + cbrands,
                                         [[html.escape(r['label'])] + [_fmt(r['values'].get(b)) for b in cbrands] for r in compare.get('rows') or []]))
            rules = topic.get('rules') or {}
            parts.append('<p><b>各平台规则对比</b></p>')
            parts.append(_html_table(['规则'] + list(rules.get('brands') or []), [[html.escape(r)] + [''] * len(rules.get('brands') or []) for r in rules.get('rows') or []]))
    if 'structure' in sections and deep.get('structure'):
        parts.append(f'<h3>{html.escape(label)} 人群结构变化</h3>')
        parts.append('<ul>' + ''.join(f'<li>{html.escape(s["text"])}</li>' for s in deep['structure']) + '</ul>')
    return ''.join(parts)

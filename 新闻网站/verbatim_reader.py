"""从问卷原始数据（Raw Data CSV）里挑用户原声。

开放题的原话在 “DQM_OpenQ_withTrans[{题号}].ResponseEval” 一列，格式是
“Question=…<span>平台名</span>…,Answer=原话,…,Score=8,Reason=relevant;”：题目里带了平台名和正负面（improved / gotten worse），
所以不需要另外对照题号。画像取 S1（年龄）、S2（性别，_1 男 _2 女）、QIncomeOf<国家>（收入档）。

返回的原声只含基本类型，可以直接存成 JSON。
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any, Callable

import kpi_anomaly as kpi
import platform_attribution

EVAL_COLUMN_RE = re.compile(r'^DQM_OpenQ_withTrans\[\{(?P<qid>[^}]+)\}\]\.ResponseEval$')
EVAL_RE = re.compile(
    r'Question=(?P<q>.*?),Answer=(?P<a>.*?)(?:,Please translate[^,]*)?,Score=(?P<s>\d+),Reason=(?P<r>[^;]*);?\s*$',
    re.S,
)
SPAN_RE = re.compile(r'<span[^>]*>(.*?)</span>', re.I | re.S)
# “哪里可以改进”（could be improved）是提意见，算负面；要先于正面规则里的 improved 判断
NEGATIVE_Q_RE = re.compile(r'gotten worse|worse|negative|did not meet|didn.t meet|dislike|not satisfied|complain|problem|'
                           r'could be improved|can be improved|should be improved|need(?:s)? to improve|room for improvement', re.I)
POSITIVE_Q_RE = re.compile(r'improved|better|positive|like most|satisfied|meet your expectations|exceed', re.I)
# 没有信息量的回答（各语言的“没有”“不知道”“都很好”）
EMPTY_ANSWER_RE = re.compile(
    r'^\W*(?:no|nada|ninguno|ninguna|n/?a|none|nothing|no s[eé]|no lo s[eé]|sin comentarios?|todo bien|nenhum|nada a declarar|'
    r'rien|aucun|je ne sais pas|niente|non so|nichts|keine|ok|bien|bueno|good|todo|tudo)\W*$', re.I)
INCOME_LABELS = {
    'low': '低收入', 'lowmiddle': '中低收入', 'middle': '中等收入', 'middlehigh': '中高收入', 'high': '高收入',
    'medium': '中等收入', 'mediumhigh': '中高收入',
}
GENDER_LABELS = {'_1': '男', '1': '男', '_2': '女', '2': '女', 'g_1': '男', 'g_2': '女'}
RECALL_Q_RE = re.compile(r'most recent purchase|last purchase|最近一次购买', re.I)
MIN_SCORE = 5
MIN_CHARS = 20


def detect_encoding(path: Path) -> str:
    """Raw Data 常见编码：UTF-16、UTF-8、中文 Windows 另存的 GBK（含少量无法映射字符）、西文 Windows 的 cp1252。"""
    sample = path.read_bytes()[:4_000_000] if path.stat().st_size < 8_000_000 else _head_bytes(path, 4_000_000)
    if sample.startswith((b'\xff\xfe', b'\xfe\xff')):
        return 'utf-16'
    try:
        sample.decode('utf-8-sig')
        return 'utf-8-sig'
    except UnicodeDecodeError as exc:
        if exc.start >= len(sample) - 4:
            return 'utf-8-sig'
    text = sample.decode('gb18030', errors='replace')
    bad = text.count('\ufffd')
    if bad <= max(3, len(sample) // 200_000) and re.search(r'[áéíóúñãõçàèêâô]', text):
        return 'gb18030'
    return 'cp1252'


def _head_bytes(path: Path, size: int) -> bytes:
    with path.open('rb') as handle:
        return handle.read(size)


def question_polarity(question: str) -> str:
    return 'negative' if NEGATIVE_Q_RE.search(question or '') else 'positive' if POSITIVE_Q_RE.search(question or '') else 'neutral'


def parse_eval(value: str) -> dict[str, Any] | None:
    match = EVAL_RE.search(value or '')
    if not match:
        return None
    question = match.group('q')
    brand = ''
    for span in SPAN_RE.findall(question):
        brand = kpi.known_brand(re.sub(r'<[^>]+>', '', span).strip()) or ''
        if brand:
            break
    plain_q = re.sub(r'<[^>]+>', '', question)
    polarity = question_polarity(plain_q)
    return {'brand': brand, 'question_text': plain_q.strip(), 'answer': match.group('a').strip(),
            'score': int(match.group('s')), 'reason': match.group('r').strip().lower(), 'polarity': polarity}


def _profile(row: dict[str, str], income_cols: list[str]) -> dict[str, str]:
    profile = {}
    gender = next(
        (GENDER_LABELS.get(str(row.get(col) or '').strip().lower())
         for col in ('S2', 'QuoSex', 'panelDetails.CintRespGender')
         if GENDER_LABELS.get(str(row.get(col) or '').strip().lower())),
        None,
    )
    if gender:
        profile['gender'] = gender
    age = str(row.get('S1') or '').strip()
    if age.isdigit() and 15 <= int(age) <= 90:
        profile['age'] = f'{age}岁'
    # 两国合并的问卷有 QIncomeOfBR、QIncomeOfMX 两列，只有本国那列有值；EU 用 TotalIncome
    income = next((str(row.get(col) or '').strip() for col in income_cols if str(row.get(col) or '').strip()), '')
    if income:
        profile['income'] = INCOME_LABELS.get(re.sub(r'[\s_\-]', '', income).lower(), income)
    return profile


def profile_text(profile: dict[str, str]) -> str:
    return '，'.join(profile[key] for key in ('gender', 'age', 'income', 'region', 'user_type') if profile.get(key))


_MONTH_Q = {'jan': 1, 'feb': 1, 'mar': 1, 'apr': 2, 'may': 2, 'jun': 2, 'jul': 3, 'aug': 3, 'sep': 3, 'oct': 4, 'nov': 4, 'dec': 4}


def waves_from_name(name: str) -> list[str]:
    """文件名里的期次：26Q4，或按月份写的 26Nov（11 月 → 26Q4）。认不出返回空列表。"""
    text = str(name or '')
    waves = {m.group(1).upper() for m in re.finditer(r'(?i)(?<![0-9a-z])(\d{2}q[1-4])(?![0-9])', text)}
    for m in re.finditer(r'(?i)(?<![0-9])(\d{2})(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)', text):
        waves.add(f'{m.group(1)}Q{_MONTH_Q[m.group(2).lower()]}')
    return sorted(waves)


def read_verbatims(path: str | Path, *, progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    """读整份 Raw Data，只留评分达标、有信息量的开放题回答。"""
    path = Path(path)
    if not path.is_file():
        raise ValueError(f'找不到原始数据文件：{path}')
    encoding = detect_encoding(path)
    csv.field_size_limit(1 << 30)
    items: list[dict[str, Any]] = []
    total = 0
    with path.open(encoding=encoding, errors='replace', newline='') as handle:
        first_line = handle.readline()
        delimiter = '\t' if first_line.count('\t') > first_line.count(',') else ','
        handle.seek(0)
        reader = csv.DictReader(handle, delimiter=delimiter)
        headers = reader.fieldnames or []
        eval_cols = [(h, EVAL_COLUMN_RE.match(h).group('qid')) for h in headers if EVAL_COLUMN_RE.match(h)]
        if not eval_cols:
            raise ValueError('原始数据里没有 “DQM_OpenQ_withTrans[{题号}].ResponseEval” 开放题列。')
        income_cols = [h for h in headers if h.lower().startswith('qincomeof') or h.lower() == 'totalincome']
        filled: dict[str, int] = {}
        serial_col = next((h for h in headers if h in ('Respondent.Serial', 'Respondent.ID', 'Serial')), '')
        for row_index, row in enumerate(reader):
            total += 1
            for h in income_cols:
                if str(row.get(h) or '').strip():
                    filled[h] = filled.get(h, 0) + 1
            if progress and row_index and row_index % 2000 == 0:
                progress(f'已读取 {row_index} 行')
            profile = None
            for column, qid in eval_cols:
                parsed = parse_eval(row.get(column) or '')
                if not parsed or not parsed['brand'] or parsed['reason'] != 'relevant' or parsed['score'] < MIN_SCORE:
                    continue
                if RECALL_Q_RE.search(parsed['question_text']):
                    continue
                answer = re.sub(r'\s+', ' ', parsed['answer'])
                if len(answer) < MIN_CHARS or EMPTY_ANSWER_RE.match(answer):
                    continue
                if profile is None:
                    profile = _profile(row, income_cols)
                items.append({'brand': parsed['brand'], 'qid': qid, 'polarity': parsed['polarity'],
                              'question': parsed['question_text'][:240], 'text': answer[:800], 'score': parsed['score'],
                              'profile': profile, 'serial': str(row.get(serial_col) or '')})
    # 市场：收入题列名带国家代码（QIncomeOfDE）；期次：文件名里的 26Q4。用来拦住别国、别季度的原声
    # 多国模板会同时有几列收入题，取真正填了的那一列；两列都填或都没填就不判断
    used = [h for h in income_cols if filled.get(h)]
    m = re.match(r'(?i)qincomeof([a-z]{2})$', used[0]) if len(used) == 1 else None
    market = m.group(1).upper() if m else ''
    waves = waves_from_name(path.name)
    return {'source': path.name, 'encoding': encoding, 'respondents': total, 'items': items,
            'country_code': market, 'waves': waves}


# 消费者原话里的说法（西、葡、法、意、德、英、日、泰、印尼/马来）。新闻用的主题词偏行业用语，原声里常见的
# variedad、catálogo、búsqueda 之类没有，单靠它们，MX 的 TTS 原声里“商品丰富度”只匹配到 1 条。
VERBATIM_TOPIC_TERMS = {
    '内容': r'transmisi|en vivo|\blives?\b|v[ií]deos?|contenido|influencer|tiktoker|streamer|creador|conte[uú]do|transmiss|ao vivo|contenu|vid[ée]o|en direct|contenuti|diretta|Inhalte|livestream|動画|ライブ|วิดีโอ|siaran langsung',
    '商品丰富度': r'variedad|cat[aá]logo|surtido|opciones de productos|m[aá]s productos|productos nuevos|novedades|muchas marcas|variedade|op[cç][õo]es|mais produtos|novidades|vari[ée]t[ée]|large choix|beaucoup de choix|nouveaut|variet[àa]|ampia scelta|Auswahl|Vielfalt|selection|more products|wide range|many brands|品揃え|種類|ความหลากหลาย|pilihan|beragam',
    '价格与促销': r'precio|barat|descuento|oferta|promoci|cup[oó]n|rebaja|env[ií]o gratis|pre[cç]o|desconto|promo[cç]|cupom|frete gr[aá]tis|\bprix\b|r[ée]duction|livraison gratuite|prezz|sconto|offert|Preis|Rabatt|Gutschein|\bprice|cheap|discount|coupon|価格|値段|安い|割引|クーポン|ราคา|ส่วนลด|harga|diskon|murah',
    '物流配送': r'env[ií]o|entrega|paquete|repartidor|lleg[óoa]|tard[aóe]|paqueter[ií]a|rastreo|frete|pacote|cheg|rastreio|livraison|colis|livreur|suivi|consegna|spedizion|pacco|corriere|Lieferung|Versand|Paket|delivery|shipping|package|arrived|courier|配送|配達|発送|届い|到着|จัดส่ง|pengiriman|penghantaran',
    '售后服务': r'devoluci|reembols|devolver|garant[ií]a|atenci[oó]n al cliente|soporte|cancelaci|devolu[cç]|troca|atendimento|retour|rembours|service client|\breso\b|rimbors|assistenza|R[üu]ckgabe|Erstattung|Kundenservice|refund|\breturn|customer service|返品|返金|คืนเงิน|คืนสินค้า|pengembalian|bayaran balik',
    '商品质量': r'calidad|original|falsificad|defectuos|\broto\b|da[ñn]ad|qualidade|defeito|quebrad|qualit[ée]|d[ée]fectueu|cass[ée]|contrefa|qualit[àa]|difettos|rotto|Qualit[äa]t|defekt|kaputt|quality|fake|broken|defective|authentic|品質|偽物|壊れ|不良|คุณภาพ|ของปลอม|kualitas|kualiti|palsu',
    '商家质量': r'vendedor|tienda|rese[ñn?]as|opiniones|calificaci|loja|avalia[cç]|vendeur|boutique|\bavis\b|venditor|negozio|recension|Verk[äa]ufer|H[äa]ndler|Bewertung|seller|store|reviews|出品者|ショップ|レビュー|ร้านค้า|ผู้ขาย|penjual|toko|ulasan',
    '搜索与发现': r'b[uú]squeda|buscar|busco|buscador|encontrar|encuentro|recomendaci|sugerencias|algoritmo|recomenda[cç]|recherch|trouver|recommandation|cercar|trovare|suggeriment|suchen|finden|Empfehlung|\bsearch|\bfind\b|recommend|検索|おすすめ|ค้นหา|แนะนำ|rekomendasi',
    '支付与安全': r'\bpagos?\b|pagar|tarjeta|seguridad|fraude|estafa|meses sin intereses|pagamento|cart[aã]o|seguran[cç]a|golpe|paiement|carte bancaire|s[ée]curit[ée]|arnaque|sicurezza|truffa|Zahlung|Sicherheit|Betrug|payment|\bcard\b|secure|scam|fraud|支払|決済|詐欺|ชำระเงิน|pembayaran|penipuan',
    '会员权益': r'membres[ií]a|suscripci|beneficios|puntos|recompensas|assinatura|benef[ií]cios|pontos|abonnement|avantages|abbonamento|vantaggi|Mitgliedschaft|Vorteile|membership|rewards',
    '产品功能与支付': r'aplicaci[oó]n|\bapp\b|interfaz|f[aá]cil de usar|navegar|aplicativo|interface|application|applicazione|Anwendung|benutzerfreundlich|easy to use|checkout',
}


def _topic_hits(text: str, dimension: str) -> int:
    hits = 0
    for pattern in (platform_attribution._DIMENSION_TOPIC_TERMS.get(dimension), VERBATIM_TOPIC_TERMS.get(dimension)):
        if pattern:
            hits += len(re.findall(pattern, text, re.I))
    return hits


def pick(verbatims: dict[str, Any] | None, brand: str, dimension: str, sign: str, *, limit: int = 2,
         used: set[str] | None = None) -> list[dict[str, Any]]:
    """为一个指标组挑原声：同平台、写到该主题；上升配正面题，下降配负面题，没有时再用中性题。"""
    if not verbatims:
        return []
    used = used if used is not None else set()
    want = 'positive' if sign == 'up' else 'negative' if sign == 'down' else ''
    brand = kpi.canonical_brand(brand)
    scored = []
    for item in verbatims.get('items') or []:
        if kpi.canonical_brand(item['brand']) != brand:
            continue
        key = f"{item.get('serial')}|{item['qid']}"
        if key in used:
            continue
        hits = _topic_hits(item['text'], dimension)
        if not hits:
            continue
        # 按题干重新判断：早先导入的数据里 “could be improved” 被记成了正面
        polarity = question_polarity(item['question']) if item.get('question') else item['polarity']
        polarity_rank = 0 if polarity == want else 1 if polarity == 'neutral' else 2
        if want and polarity_rank == 2:
            continue
        length = len(item['text'])
        scored.append(((polarity_rank, -min(hits, 3), -item['score'], abs(length - 140)), key, item))
    scored.sort(key=lambda entry: entry[0])
    picked = []
    for _, key, item in scored[:limit]:
        used.add(key)
        picked.append(dict(item))
    return picked


def _batch_json_api(
    items: list[dict[str, Any]],
    call_api: Callable[[list[dict[str, str]]], Any] | None,
    *,
    system: str,
    rules: list[str],
    value_key: str,
    batch_size: int = 20,
) -> dict[int, str]:
    """按批调用大模型并返回 {全局序号: 文本}；无模型或单批失败时跳过。"""
    out: dict[int, str] = {}
    if call_api is None or not items:
        return out
    for offset in range(0, len(items), batch_size):
        batch = items[offset:offset + batch_size]
        messages = [
            {'role': 'system', 'content': system},
            {'role': 'user', 'content': json.dumps({
                'rules': rules,
                'items': [{'id': i, **item} for i, item in enumerate(batch)],
            }, ensure_ascii=False)},
        ]
        try:
            payload = call_api(messages)
        except Exception:
            continue
        for entry in (payload.get('items') if isinstance(payload, dict) else None) or []:
            try:
                index = int(entry.get('id'))
            except (TypeError, ValueError, AttributeError):
                continue
            val = re.sub(r'\s+', ' ', str(entry.get(value_key) or '')).strip()
            if 0 <= index < len(batch) and val:
                out[offset + index] = val
    return out


def translate_texts(texts: list[str], call_api: Callable[[list[dict[str, str]]], Any] | None, *,
                    system: str, rules: list[str], batch_size: int = 20) -> dict[int, str]:
    """批量译成中文，返回 {序号: 译文}；没有模型或某批失败时那几条不返回。"""
    raw = _batch_json_api(
        [{'text': t} for t in texts], call_api, system=system,
        rules=rules + ['只返回 JSON：{"items": [{"id": 输入的 id, "zh": "译文"}]}'],
        value_key='zh', batch_size=batch_size,
    )
    return {i: zh for i, zh in raw.items() if len(zh) <= len(texts[i]) * 3}


def translate(quotes: list[dict[str, Any]], call_api: Callable[[list[dict[str, str]]], Any] | None) -> None:
    """原声补中文译文（就地写入 zh）。没有模型或调用失败时留空，交付稿里标“译文待补”。"""
    pending = [q for q in quotes if q.get('text') and not q.get('zh')]
    if not pending or call_api is None:
        return
    done = translate_texts(
        [q['text'] for q in pending], call_api,
        system='你是市场研究公司的翻译，把消费者原话译成自然、忠实的简体中文。只返回 JSON。',
        rules=['逐条翻译，不增删内容，不改语气；品牌名保留原文。'],
    )
    for index, zh in done.items():
        pending[index]['zh'] = zh


def summarize_rows(rows: list[dict[str, Any]], call_api: Callable[[list[dict[str, str]]], Any] | None) -> dict[int, str]:
    """为大表「用户原声」列生成一句中文观点提炼，返回 {row['id']: summary}。"""
    if call_api is None or not rows:
        return {}
    indexed = _batch_json_api(
        rows, call_api,
        system='你是市场研究公司的资深分析师，根据消费者原话写一句中文观点提炼。只返回 JSON。',
        rules=[
            '每行写一句中文观点提炼，以“用户认为”或“用户反馈”开头，不超过 50 字，只依据给出的原话，不编造',
            '只返回 JSON：{"items": [{"id": 输入的 id, "summary": "提炼句"}]}',
        ],
        value_key='summary', batch_size=15,
    )
    out: dict[int, str] = {}
    for pos, summary in indexed.items():
        row_id = rows[pos].get('id', pos)
        out[row_id] = summary
    return out


def quote_text(item: dict[str, Any]) -> str:
    """交付稿写法：原话（译文）——平台用户，画像。"""
    zh = item.get('zh') or ''
    text = str(item.get('text') or '')
    if len(text) > 160:
        text = text[:159] + '…'
    author = f"——{item['brand']}用户" + (f"，{profile_text(item.get('profile') or {})}" if profile_text(item.get('profile') or {}) else '')
    return f"“{text}”" + (f"（{zh}）" if zh else '（译文待补）') + author

#!/usr/bin/env python3
"""Build the whaisheng operation inventory from the approved locator index.

The index is a locator for original public posts. Keyword matches remain
reviewable records; they are not broker-confirmed fills or P&L calculations.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sqlite3
from collections import Counter
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
BAD = {'今天','今日','主控','板块','科技','股份','市场','新股','连板','指数','青海','安邦','环球印务'}
ALIASES = {'宇树':'宇树','青山':'青山纸业','山鹰':'山鹰国际','全筑':'全筑股份','汇洲':'汇洲智能','文投':'文投控股','华映':'华映科技','生益':'生益科技','顺灏':'顺灏股份','西昌':'西昌电力','真视通':'真视通','中京':'中京电子','广百':'广百股份','闽发':'闽发铝业','利欧':'利欧股份','博菲':'博菲电气','金圆':'金圆股份','中超':'中超控股','跃岭':'跃岭股份','龙州':'龙洲股份','龙洲':'龙洲股份','航发':'航发动力','神剑':'神剑股份','安通':'安通控股','瑞康':'瑞康医药','海欣':'海欣食品','道明':'道明光学','茂业':'茂业商业','榕基':'榕基软件','大业':'大业股份','南商':'南京商旅','信维':'信维通信','百大':'百大集团','再升':'再升科技','中锐':'中锐股份','中电鑫龙':'中电鑫龙','天圣':'天圣制药','东山':'东山精密','金牛':'金牛化工','深物业':'深物业A','时代万恒':'时代万恒','襄阳轴承':'襄阳轴承','众泰':'众泰汽车'}
FIELDS = ['id','post_date','trade_date','date_confidence','postedAt','sourceTitle','sourceUrl','name_original','code','action','state','record_basis','dateBasis','actionTags','summary','excerpt']

def parse_records(path):
    match = re.search(r'Object\.freeze\((\[.*\])\);', Path(path).read_text(encoding='utf-8'))
    if not match: raise ValueError(f'无法解析索引: {path}')
    return json.loads(match.group(1))

def read_names(archive):
    conn = sqlite3.connect(Path(archive).resolve().as_uri() + '?mode=ro', uri=True)
    try: return {row[0]: row[1] for row in conn.execute('SELECT code,name FROM stocks')}
    finally: conn.close()

def action_for(text, tags, name, allow_fallback=False):
    pos = text.find(name); window = text[max(0, pos-45):pos+len(name)+45] if pos >= 0 else text
    if any(k in window for k in ('没卖','不卖','未卖','继续持有','继续格局','锁仓')) and not any(k in window for k in ('卖出','止盈','核了','核啦','炸板卖','竞价卖','卖出一半')): return 'hold','holding'
    if any(k in window for k in ('没成交','未成交','废单','没打进去')): return 'order_unfilled','unfilled'
    if '挂卖单' in window or ('挂单' in window and any(k in window for k in ('卖','不高开不留'))): return 'order_pending','pending'
    if any(k in window for k in ('止盈','止损','卖出','卖了','竞价卖','核了','核啦','核出','出啦','卖','出局','撤了','撤啦','减亏','空了','炸板卖','冲高')): return 'sell','closed'
    if any(k in window for k in ('格局','持有','锁仓','还在','继续')) and not any(k in window for k in ('卖','出啦','核')): return 'hold','holding'
    if any(k in window for k in ('买入','买了','低吸','打板','半路','介入','开了','上了','加了一笔','加仓','竞价买','回封','跟排','接了一笔','补票','进了','做了')): return 'buy','filled'
    if allow_fallback:
        if any('买入' in t for t in tags): return 'buy','filled'
        if any('卖出' in t for t in tags): return 'sell','closed'
        if any('持仓' in t for t in tags): return 'hold','holding'
        if any('挂单' in t for t in tags): return 'order_pending','pending'
    return 'watch_only','watch'

def build_rows(records, names):
    matchers = [(name, code, name) for code,name in names.items() if name and len(name) >= 2]
    for alias, canonical in ALIASES.items():
        code = next((c for c,n in names.items() if n == canonical), '')
        matchers.append((alias, code, canonical))
    matchers = [m for m in sorted(set(matchers), key=lambda x: len(x[0]), reverse=True) if m[0] not in BAD]
    rows=[]; seen=set()
    for rec in records:
        text=rec['excerpt']; post=rec.get('postedAt','')[:10]; basis=rec.get('dateBasis','')
        confidence='high' if any(k in basis for k in ('原文提到当日操作','原文明确','原文明示','原文称“昨天”','原帖标题注明')) else 'medium'
        trade=rec.get('date','') if confidence == 'high' else ''
        found=list(dict.fromkeys((token,code,canonical) for token,code,canonical in matchers if token in text))
        if not found and any(k in text for k in ('买','卖','进','出','低吸','打板','格局','挂单','炸板')):
            action,state=action_for(text,rec['actionTags'],''); key=(rec['id'],'')
            if key not in seen:
                rows.append({**rec,'post_date':post,'trade_date':trade,'date_confidence':confidence,'name_original':'未指明标的','code':'','action':action,'state':state,'record_basis':'indexed_excerpt'}); seen.add(key)
            continue
        for token,code,canonical in found:
            action,state=action_for(text,rec['actionTags'],token,allow_fallback=len(found)==1); key=(rec['id'],canonical,action)
            if key in seen: continue
            rows.append({**rec,'post_date':post,'trade_date':trade,'date_confidence':confidence,'name_original':canonical or token,'code':code,'action':action,'state':state,'record_basis':'indexed_excerpt'}); seen.add(key)
    return rows

def main(argv=None):
    parser=argparse.ArgumentParser(); parser.add_argument('--index',type=Path,default=ROOT/'web/whaisheng-actions.js'); parser.add_argument('--archive',type=Path); parser.add_argument('--output',type=Path,default=ROOT/'skills/whaisheng-ladder-backtest/references/indexed-trade-ledger.csv'); args=parser.parse_args(argv)
    sys.path.insert(0,str(ROOT))
    if args.archive is None:
        import database; args.archive=Path(database.local_db_path()).resolve()
    rows=build_rows(parse_records(args.index),read_names(args.archive)); args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=FIELDS,extrasaction='ignore',lineterminator='\n'); writer.writeheader(); writer.writerows(rows)
    print(json.dumps({'candidate_rows':len(rows),'named':sum(bool(r['code']) for r in rows),'unnamed':sum(not r['code'] for r in rows),'actions':dict(Counter(r['action'] for r in rows))},ensure_ascii=False))

if __name__ == '__main__': main()

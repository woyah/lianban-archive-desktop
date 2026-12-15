"""Dated, unadjusted minute prices over the public Tongdaxin quote connection.

Wire format reference: tdxrs d07543b, src/protocol/constants.rs and
src/net/client.rs, https://github.com/jiangtaovan/tdxrs.

Copyright (c) 2026 Chiang Tao
Copyright (c) 2026 tdxrs Contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

from datetime import date, datetime, time
from math import isfinite
import re
from socket import create_connection
from struct import pack, unpack_from, error as StructError
from threading import Lock, local
from time import monotonic, sleep
from types import SimpleNamespace
from zlib import decompress, error as InflateError


HOSTS = ("159.75.55.232", "121.37.207.165", "180.153.18.170")
SETUP = (
    bytes.fromhex("0c0218930001030003000d0001"),
    bytes.fromhex("0c0218940001030003000d0002"),
    bytes.fromhex("0c031899000120002000db0fd5d0c9ccd6a4a8af0000008fc22540130000d500c9ccbdf0d7ea00000002"),
)
HISTORY = bytes.fromhex("0c01300001010d000d00b40f")
TRANSACTIONS = bytes.fromhex("0c013001000112001200b50f")
LIST_COUNT = bytes.fromhex("0c0c186c0001080008004e04010075c73301")
LIST_PAGE = bytes.fromhex("0c01186401010600060050040100")
EXCHANGE = {"sz": 0, "sh": 1, "bj": 2}
_worker = local()
_pace = Lock()
_next_request = 0.0
_retry_after = 0.0


def _read_exact(stream, size):
    data = bytearray()
    while len(data) < size:
        part = stream.recv(size - len(data))
        if not part:
            raise OSError("通达信行情连接已关闭")
        data.extend(part)
    return data


def _exchange(stream, packet):
    stream.sendall(packet)
    header = _read_exact(stream, 16)
    packed, raw = unpack_from("<HH", header, 12)
    payload = _read_exact(stream, packed)
    if packed != raw:
        try:
            payload = decompress(payload)
        except InflateError as exc:
            raise OSError("通达信分时帧无法解压") from exc
    if len(payload) != raw:
        raise OSError("通达信分时帧长度不符")
    return payload


def _open():
    global _retry_after
    for host in HOSTS:
        try:
            stream = create_connection((host, 7709), timeout=2)
            try:
                for packet in SETUP:
                    _exchange(stream, packet)
            except OSError:
                stream.close()
                raise
            return stream
        except OSError:
            continue
    _retry_after = monotonic() + 300
    raise OSError("通达信历史分时暂无法连接")


def _decode_session(payload):
    count, previous_close = unpack_from("<Hf", payload) if len(payload) >= 6 else (0, 0)
    if not 0 < count <= 240:
        raise ValueError("通达信未提供可核验的交易日分时")
    position, price = 6, 0
    points = []
    try:
        for _ in range(count):
            for field in range(3):
                first = payload[position]
                position += 1
                value, shift, part = first & 63, 6, first
                while part & 128:
                    part = payload[position]
                    position += 1
                    value |= (part & 127) << shift
                    shift += 7
                    if shift > 41:
                        raise ValueError("通达信分钟数据变长数字无效")
                if field == 0:
                    price += -value if first & 64 else value
            points.append((price, -value if first & 64 else value))
    except IndexError as exc:
        raise ValueError("通达信分时记录不完整") from exc
    if position != len(payload) or any(price <= 0 or volume < 0 for price, volume in points):
        raise ValueError("通达信分时价量或记录长度无效")
    return previous_close, points


def decode_prices(payload):
    """A complete session has 240 records, ending at 14:59 and 15:00."""
    _, points = _decode_session(payload)
    if len(points) != 240:
        raise ValueError("通达信未提供完整交易日分时")
    return {"start_price": points[-2][0] / 100, "close": points[-1][0] / 100}


def _request(packet):
    global _next_request
    stream = getattr(_worker, "stream", None)
    if stream is None:
        if monotonic() < _retry_after:
            raise OSError("通达信历史分时暂无法连接")
        stream = _worker.stream = _open()
    try:
        with _pace:
            remaining = _next_request - monotonic()
            if remaining > 0:
                sleep(remaining)
            _next_request = monotonic() + 0.10
        return _exchange(stream, packet)
    except OSError:
        stream.close()
        _worker.stream = None
        raise


def _identity(symbol, day):
    if not isinstance(symbol, str) or not re.fullmatch(r"(?:sz|sh|bj)[0-9]{6}", symbol):
        raise ValueError("历史行情证券代码无效")
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("历史行情日期无效")


def _history(symbol, day):
    _identity(symbol, day)
    return _request(HISTORY + pack("<IB6s", int(day.replace("-", "")), EXCHANGE[symbol[:2]], symbol[2:].encode("ascii")))


def stock_history(symbol, day):
    """240 actual minute-end prices; this protocol supplies no turnover amount."""
    payload = _history(symbol, day)
    previous, rows = _decode_session(payload)
    if not isfinite(previous) or previous <= 0:
        raise ValueError("通达信历史分时昨收无效")
    points = []
    for index, (price, volume) in enumerate(rows):
        minute = 571 + index if index < 120 else 661 + index
        points.append({"time": f"{minute // 60:02}:{minute % 60:02}", "price": price / 100,
                       "volume": volume * 100, "amount": None, "average": None})
        if index == 0:
            points[-1]["includes_auction"] = True
    return {"previous_close": round(previous, 2), "points": points, "raw": payload}


def _integer(payload, position):
    first = payload[position]
    position += 1
    value, shift, part = first & 63, 6, first
    while part & 128:
        part = payload[position]
        position += 1
        value |= (part & 127) << shift
        shift += 7
        if shift > 41:
            raise ValueError("通达信成交记录变长数字无效")
    return (-value if first & 64 else value), position


def auction_history(symbol, day, previous_close, *, trade_pages=None):
    """Walk newest-first pages to the dated 09:25 trade, never virtual orders.

    Public protocol facts: pytdx get_history_transaction_data (0x0fb5).
    Pagination starts at the end of the day; each page itself is chronological.
    """
    _identity(symbol, day)
    evidence = bytearray()
    newer_start = None
    for offset in range(0, 64001, 2000):
        packet = TRANSACTIONS + pack("<IH6sHH", int(day.replace("-", "")),
                                     EXCHANGE[symbol[:2]], symbol[2:].encode("ascii"), offset, 2000)
        payload = _request(packet)
        evidence.extend(pack('<I', len(payload)) + payload)
        if len(payload) < 6:
            raise ValueError("通达信历史成交帧不完整")
        count, reference = unpack_from('<Hf', payload)
        if not 0 <= count <= 2000 or not isfinite(reference) or abs(reference - previous_close) > .021:
            raise ValueError("通达信历史成交数量或所选日昨收不符")
        position, price, last_clock, matches = 6, 0, None, []
        trades = []
        try:
            for index in range(count):
                clock = unpack_from('<H', payload, position)[0]
                position += 2
                change, position = _integer(payload, position)
                volume, position = _integer(payload, position)
                side, position = _integer(payload, position)
                _, position = _integer(payload, position)
                price += change
                regular = clock == 565 or 570 <= clock <= 690 or 780 <= clock <= 900
                after_close = 900 < clock <= 930 and side == 5
                if not (regular or after_close) or last_clock is not None and clock < last_clock or price <= 0 or volume < 0 or regular and side not in (0, 1, 2):
                    raise ValueError("通达信历史成交时刻或价量无效")
                if index == 0 and newer_start is not None and clock > newer_start:
                    raise ValueError("通达信历史成交分页顺序无效")
                if index == 0:
                    first_clock = clock
                last_clock = clock
                if trade_pages is not None and regular and volume:
                    trades.append((clock, price))
                if clock == 565:
                    matches.append({"time": "09:25", "price": price / 100, "volume": volume * 100,
                                    "amount": round(price * volume, 2)})
        except (IndexError, StructError) as exc:
            raise ValueError("通达信历史成交记录不完整") from exc
        if newer_start is not None and last_clock is not None and last_clock > newer_start:
            raise ValueError("通达信历史成交分页顺序无效")
        if position != len(payload) or len(matches) > 1:
            raise ValueError("通达信历史成交长度无效或竞价撮合记录重复")
        if trade_pages is not None:
            trade_pages.append(trades)
        if matches:
            return {"points": matches, "raw": bytes(evidence)}
        if count < 2000:
            return {"points": [], "raw": bytes(evidence)}
        newer_start = first_clock
    raise ValueError("历史成交超过分页上限，尚未核查到开盘竞价")


def close_prices(symbol, day):
    return decode_prices(_history(symbol, day))


def index_history(symbol, day):
    previous_close, minute_rows = _decode_session(_history(symbol, day))
    if not isfinite(previous_close) or previous_close <= 0:
        raise ValueError("通达信指数昨收无效")
    selected = date.fromisoformat(day)
    points = []
    for index, (price, volume) in enumerate(minute_rows):
        minute = 571 + index if index < 120 else 661 + index
        clock = time(*divmod(minute, 60))
        points.append(SimpleNamespace(time=datetime.combine(selected, clock), time_label=clock.strftime("%H:%M"),
                                      price=price / 100, volume=volume))
    return SimpleNamespace(code=symbol[2:], trading_date=selected, prev_close=round(previous_close, 2), points=points)


def index_directory():
    indexed = {}
    with _open() as stream:
        response = _exchange(stream, LIST_COUNT)
        total = unpack_from("<H", response)[0] if len(response) >= 2 else 0
        for offset in range(0, total, 1000):
            page = _exchange(stream, LIST_PAGE + pack("<H", offset))
            count = unpack_from("<H", page)[0] if len(page) >= 2 else 0
            if count != min(total - offset, 1000) or len(page) != 2 + count * 29:
                raise OSError("通达信证券目录分页不完整")
            for start in range(2, len(page), 29):
                code = bytes(page[start:start + 6]).decode("ascii", errors="replace")
                if "880301" <= code <= "880497" or "880981" <= code <= "880993":
                    name = bytes(page[start + 8:start + 16]).rstrip(b"\0").decode("gb18030").strip()
                    if name:
                        indexed[code] = name
    if not indexed:
        raise OSError("通达信行业指数目录暂无资料")
    return [{"code": "TDX" + code, "name": name} for code, name in sorted(indexed.items())]

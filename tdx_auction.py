"""Read dated indicative auction snapshots using the public 7709 protocol.

Wire facts: command 0x056a, 28-byte request, count + 16-byte records.
See docs/STOCK-CARD-CHARTS.md for provenance and verified coverage.
This adapter uses the standard library, without an ELTDX dependency.
"""
from math import isfinite
from socket import create_connection
from struct import pack, unpack_from, iter_unpack
from threading import Lock
from time import monotonic, sleep
from zlib import decompress, error as InflateError

import tdx_minutes


# Ordinary minute servers can return empty frames for this command.
HOSTS = ('180.153.18.170', '58.34.106.207', '120.253.221.207')
SOURCE = '通达信历史竞价过程快照'
_pace = Lock()
_next_request = 0.0


def decode(payload):
    if len(payload) < 2:
        raise ValueError('竞价过程帧不完整')
    count = unpack_from('<H', payload)[0]
    if count > 500 or len(payload) != 2 + count * 16:
        raise ValueError('竞价过程记录数量或长度无效')
    points, previous = [], -1
    for minute, price, matched, unmatched, reserved, second in iter_unpack('<HfIiBB', payload[2:]):
        stamp = minute * 60 + second
        opening = 555 * 60 <= stamp <= 565 * 60
        closing = 897 * 60 <= stamp <= 900 * 60
        # Some Shanghai responses include a final update at 09:25:01.
        # Validate the boundary minute, but keep only the requested opening
        # interval below. Such an update is never an actual 09:25 trade.
        boundary_update = minute in (565, 900)
        if second > 59 or stamp < previous or not (opening or closing or boundary_update) or reserved != 0:
            raise ValueError('竞价过程时间、顺序或保留字段无效')
        if not isfinite(price) or price <= 0:
            raise ValueError('竞价过程价格无效')
        previous = stamp
        if opening:
            point = {'time': f'{minute // 60:02}:{minute % 60:02}:{second:02}',
                'price': round(price, 3), 'matched_volume': matched * 100,
                'unmatched_volume': abs(unmatched) * 100,
                'unmatched_side': 'buy' if unmatched > 0 else 'sell' if unmatched < 0 else 'none',
                'kind': 'indicative'}
            # The public frame has second precision; multiple updates can share
            # that second. Keep its final observation without adding timestamps.
            # The full frame, including earlier updates, is archived unchanged.
            if points and points[-1]['time'] == point['time']:
                points[-1] = point
            else:
                points.append(point)
    return points


def _fetch(host, request):
    global _next_request
    with _pace:
        delay = _next_request - monotonic()
        if delay > 0:
            sleep(delay)
        _next_request = monotonic() + .15
    with create_connection((host, 7709), timeout=2) as stream:
        for setup in tdx_minutes.SETUP:
            tdx_minutes._exchange(stream, setup)
        stream.sendall(request)
        header = tdx_minutes._read_exact(stream, 16)
        if header[:4] != bytes.fromhex('b1cb7400') or header[5:9] != request[1:5] or header[10:12] != request[10:12]:
            raise ValueError('竞价过程响应与请求不符')
        packed_size, raw_size = unpack_from('<HH', header, 12)
        if not 2 <= raw_size <= 8002 or packed_size > 8100:
            raise ValueError('竞价过程响应长度无效')
        payload = tdx_minutes._read_exact(stream, packed_size)
        if packed_size != raw_size:
            try:
                payload = decompress(payload)
            except InflateError as exc:
                raise ValueError('竞价过程响应无法解压') from exc
        if len(payload) != raw_size:
            raise ValueError('竞价过程解压长度不符')
        return payload


def history(symbol, day):
    tdx_minutes._identity(symbol, day)
    body = pack('<BB6sIIIII', tdx_minutes.EXCHANGE[symbol[:2]], 0,
                symbol[2:].encode('ascii'), int(day.replace('-', '')), 3, 0, 0, 500)
    request = pack('<BIBHHH', 12, 0x30000020, 1, 30, 30, 0x056a) + body
    errors = []
    for host in HOSTS:
        try:
            raw = _fetch(host, request)
            points = decode(raw)
            if len(points) < 2:
                raise ValueError('来源未保存该日开盘竞价过程')
            return {'date': day, 'code': symbol[2:], 'points': points, 'raw': raw}
        except (OSError, ValueError) as exc:
            errors.append(str(exc))
    raise ValueError('历史竞价过程未取得：' + '；'.join(dict.fromkeys(errors))[:200])

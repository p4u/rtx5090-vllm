import json
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

import helpers
import state
import tokens

MAD = ZoneInfo("Europe/Madrid")


def at(*args, tz=MAD) -> float:
    return datetime(*args, tzinfo=tz).timestamp()


class Clock:
    def __init__(self, t: float):
        self.t = t

    def __call__(self) -> float:
        return self.t


def make_store(toks, t=None):
    helpers.reset_data_dir()
    clock = Clock(t if t is not None else at(2026, 12, 15, 12, 0))
    return tokens.Store(toks, state.DATA_DIR / "usage.json", clock=clock), clock


def tok(**fields):
    return tokens.new_token("t", secret="sk-" + fields.pop("sec", "a"), **fields)


def use(store, secret, prompt=0, completion=0, status=200):
    ticket, denial = store.begin(secret, "POST", "/v1/chat/completions", "192.0.2.1", "ua")
    if ticket:
        ticket.status, ticket.prompt, ticket.completion = status, prompt, completion
        ticket.release()
    return denial


class WindowTest(unittest.TestCase):
    """Window matching, overnight windows and the DST change."""

    def check(self, windows, cases):
        for when, expected in cases:
            with self.subTest(when=when):
                self.assertEqual(tokens.window_matches(windows, at(*when), MAD), expected)

    def test_weekends(self):
        self.check([{"days": [5, 6], "start": "00:00", "end": "24:00"}], [
            ((2026, 12, 19, 0, 0), True), ((2026, 12, 20, 23, 59), True),
            ((2026, 12, 21, 0, 0), False)])

    def test_weekday_evenings(self):
        self.check([{"days": [0, 1, 2, 3, 4], "start": "18:00", "end": "21:00"}], [
            ((2026, 12, 15, 17, 59), False), ((2026, 12, 15, 18, 0), True),
            ((2026, 12, 15, 20, 59), True), ((2026, 12, 15, 21, 0), False)])

    def test_overnight_belongs_to_its_start_day(self):
        self.check([{"days": [4], "start": "22:00", "end": "02:00"}], [
            ((2026, 12, 18, 21, 59), False), ((2026, 12, 18, 22, 0), True),
            ((2026, 12, 19, 1, 59), True), ((2026, 12, 19, 2, 0), False),
            ((2026, 12, 19, 22, 30), False)])

    def test_dst_spring_forward(self):
        self.check([{"days": [6], "start": "01:00", "end": "04:00"}], [
            ((2027, 3, 28, 0, 59), False), ((2027, 3, 28, 1, 59), True),
            ((2027, 3, 28, 3, 0), True), ((2027, 3, 28, 3, 59), True),
            ((2027, 3, 28, 4, 0), False)])
        self.assertEqual(at(2027, 3, 28, 3, 0) - at(2027, 3, 28, 1, 59), 60)


ALL_FAIL = dict(enabled=False, expires=0, tz="Europe/Madrid",
                windows=[{"days": [5, 6], "start": "00:00", "end": "24:00"}],
                quota={"period": "day", "tokens": 10}, rate_per_min=1, max_concurrent=1)


class AccessTest(unittest.TestCase):
    """The access decision: order, limiters, quota periods, status."""

    def test_unknown_and_oversized_bearer(self):
        store, _ = make_store([tok()])
        for bearer in (None, "", "sk-b", "sk-a" + "x" * 300):
            _, d = store.begin(bearer, "GET", "/v1/models", "ip", "")
            self.assertEqual((d.status, d.code), (401, "invalid_api_key"))
        self.assertIsNone(store.begin("sk-a", "GET", "/v1/models", "ip", "")[1])

    def test_each_check_alone(self):
        cases = [
            (dict(enabled=False), 403, "token_disabled"),
            (dict(expires=1), 403, "token_expired"),
            (dict(tz="Europe/Madrid", windows=ALL_FAIL["windows"]), 403, "outside_allowed_hours"),
        ]
        for fields, status, code in cases:
            with self.subTest(code=code):
                store, _ = make_store([tok(**fields)])
                d = use(store, "sk-a")
                self.assertEqual((d.status, d.code), (status, code))
                self.assertEqual(store.usage[store.lookup("sk-a")["id"]]["denied"], {code: 1})

    def test_quota_rate_and_concurrency_alone(self):
        store, _ = make_store([tok(quota={"period": "day", "tokens": 10})])
        self.assertIsNone(use(store, "sk-a", 6, 4))
        self.assertEqual(use(store, "sk-a").code, "quota_exceeded")
        store, _ = make_store([tok(rate_per_min=1)])
        self.assertIsNone(use(store, "sk-a"))
        self.assertEqual(use(store, "sk-a").code, "rate_limited")
        store, _ = make_store([tok(max_concurrent=1)])
        held, _ = store.begin("sk-a", "POST", "/v1/x", "ip", "")
        d = use(store, "sk-a")
        self.assertEqual((d.status, d.code, d.retry_after), (429, "too_many_concurrent", 1))
        held.release()
        self.assertIsNone(use(store, "sk-a"))

    def test_order_of_the_table(self):
        store, clock = make_store([tok(**ALL_FAIL)], t=at(2026, 12, 15, 12, 0))
        t = store.tokens[next(iter(store.tokens))]
        store.usage[t["id"]] = tokens._new_usage()
        store.usage[t["id"]]["period"] = {"key": "2026-12-15", "tokens": 10}
        expected = ["token_disabled", "token_expired", "outside_allowed_hours",
                    "quota_exceeded"]
        for code, lift in zip(expected, ("enabled", "expires", "windows", "quota")):
            self.assertEqual(use(store, "sk-a").code, code)
            t[lift] = True if lift == "enabled" else None
        # rate_per_min=1 and max_concurrent=1 remain: the first request is held
        held, d = store.begin("sk-a", "POST", "/v1/x", "ip", "")
        self.assertIsNone(d)
        self.assertEqual(use(store, "sk-a").code, "rate_limited")
        t["rate_per_min"] = None
        self.assertEqual(use(store, "sk-a").code, "too_many_concurrent")
        held.release()

    def test_status_follows_the_table(self):
        store, _ = make_store([tok(**ALL_FAIL)])
        t = next(iter(store.tokens.values()))
        self.assertEqual(store.status(t), "disabled")
        t.update(enabled=True)
        self.assertEqual(store.status(t), "expired")
        t.update(expires=None)
        self.assertEqual(store.status(t), "outside_hours")
        t.update(windows=None, quota=None)
        self.assertEqual(store.status(t), "active")

    def test_rate_limit_window(self):
        store, clock = make_store([tok(rate_per_min=3)])
        for i in range(3):
            self.assertIsNone(use(store, "sk-a"))
            clock.t += 10
        d = use(store, "sk-a")
        self.assertEqual(d.code, "rate_limited")
        self.assertTrue(0 < d.retry_after <= 60, d.retry_after)
        self.assertEqual(d.retry_after, 30)
        clock.t += 30
        self.assertIsNone(use(store, "sk-a"))

    def test_quota_resets_in_the_token_zone(self):
        # 23:50 Madrid is 22:50 UTC; 00:10 Madrid the next day is still the same UTC day.
        store, clock = make_store([tok(tz="Europe/Madrid", quota={"period": "day", "tokens": 100})],
                                  t=at(2026, 12, 15, 23, 50))
        self.assertIsNone(use(store, "sk-a", 90, 9))
        self.assertIsNone(use(store, "sk-a"))             # 99 < 100
        self.assertIsNone(use(store, "sk-a", 1, 0))        # now exactly 100
        d = use(store, "sk-a")
        self.assertEqual(d.code, "quota_exceeded")
        self.assertEqual(d.retry_after, 600)               # to local midnight
        clock.t = at(2026, 12, 16, 0, 10)
        self.assertIsNone(use(store, "sk-a"))

    def test_month_quota_retry_after(self):
        store, clock = make_store([tok(tz="Europe/Madrid", quota={"period": "month", "tokens": 1})],
                                  t=at(2026, 12, 31, 23, 0))
        use(store, "sk-a", 1)
        d = use(store, "sk-a")
        self.assertEqual(d.retry_after, int(at(2027, 1, 1, 0, 0) - clock.t))

    def test_expiry_boundary(self):
        store, clock = make_store([tok(expires=2000000000)], t=2000000000 - 1)
        self.assertIsNone(use(store, "sk-a"))
        clock.t += 1
        self.assertEqual(use(store, "sk-a").code, "token_expired")

    def test_broken_zone(self):
        store, _ = make_store([tok(tz="Nowhere/Gone", windows=ALL_FAIL["windows"],
                                   quota={"period": "day", "tokens": 5})])
        self.assertEqual(use(store, "sk-a").code, "outside_allowed_hours")
        t = next(iter(store.tokens.values()))
        self.assertTrue(store.summary(t)["tz_error"])
        t["windows"] = None
        self.assertIsNone(use(store, "sk-a", 1))          # quota period falls back to UTC


class ValidationTest(unittest.TestCase):
    """Validation (store side; the API's 422 is in test_api)."""

    def bad(self, body, field, partial=False):
        with self.assertRaises(tokens.Invalid) as cm:
            tokens.validate(body, partial)
        self.assertTrue(cm.exception.field.startswith(field), cm.exception.field)

    def test_rejections(self):
        w = {"days": [1], "start": "10:00", "end": "11:00"}
        self.bad({"name": "a", "tz": "Mars/Base"}, "tz")
        self.bad({"name": "a", "tz": "localtime"}, "tz")
        self.bad({"name": "a", "tz": ["UTC"]}, "tz")
        self.bad({"name": "a", "windows": [{**w, "start": "25:00"}]}, "windows[0].start")
        self.bad({"name": "a", "windows": [{**w, "end": "00:00"}]}, "windows[0].end")
        self.bad({"name": "a", "windows": [{**w, "days": []}]}, "windows[0].days")
        self.bad({"name": "a", "windows": [{**w, "end": "10:00"}]}, "windows[0].end")
        self.bad({"name": "a", "windows": [w] * 17}, "windows")
        self.bad({"name": "a", "colour": "red"}, "colour")
        self.bad({"name": "a", "rate_per_min": -1}, "rate_per_min")
        self.bad({"name": "a", "rate_per_min": True}, "rate_per_min")
        self.bad({"name": "a", "max_concurrent": 1.0}, "max_concurrent")
        self.bad({"name": "a", "enabled": 1}, "enabled")
        self.bad({"name": "a", "expires": 4102444801}, "expires")
        self.bad({"name": "a", "quota": {"period": "week", "tokens": 5}}, "quota.period")
        self.bad({"name": "  "}, "name")
        self.bad({"name": "a\x1bb"}, "name")
        self.bad({"name": "x" * 65}, "name")
        self.bad({"name": "a", "note": "x" * 501}, "note")
        self.bad({}, "name")
        self.bad({"secret": "x"}, "secret", partial=True)
        self.bad({"id": "x"}, "id", partial=True)

    def test_accepts(self):
        v = tokens.validate({"name": "  pi laptop ", "tz": "Europe/Madrid", "expires": 0,
                             "windows": [{"days": [6, 5, 5], "start": "22:00", "end": "24:00"}],
                             "quota": {"period": "month", "tokens": 10**12}}, False)
        self.assertEqual(v["name"], "pi laptop")
        self.assertEqual(v["windows"][0]["days"], [5, 6])
        self.assertEqual(tokens.validate({"note": ""}, True), {"note": ""})
        self.assertIn("UTC", tokens.TIMEZONES)
        self.assertNotIn("localtime", tokens.TIMEZONES)


class UsageTest(unittest.TestCase):
    """Usage persistence, rotation and deletion."""

    def test_failed_flush_waits_30s_before_retry(self):
        store, clock = make_store([tok()])
        calls = []
        def boom():
            calls.append(clock.t)
            raise OSError("disk full")
        store.flush = boom
        use(store, "sk-a", 1, 1)
        clock.t += 30
        with self.assertRaises(OSError):
            store.maybe_flush()
        clock.t += 5
        self.assertFalse(store.maybe_flush())
        self.assertEqual(len(calls), 1)
        clock.t += 25
        with self.assertRaises(OSError):
            store.maybe_flush()
        self.assertEqual(len(calls), 2)

    def test_flush_timing_and_rebuild(self):
        store, clock = make_store([tok(tz="Europe/Madrid", quota={"period": "day", "tokens": 50})])
        path = store.usage_path
        t0 = clock.t
        self.assertFalse(store.maybe_flush())
        use(store, "sk-a", 3, 4)
        clock.t = t0 + 29
        self.assertFalse(store.maybe_flush())
        clock.t = t0 + 30
        self.assertTrue(store.maybe_flush())
        on_disk = path.read_bytes()
        clock.t += 300
        self.assertFalse(store.maybe_flush())             # unchanged: not rewritten
        self.assertEqual(path.read_bytes(), on_disk)
        tid = next(iter(store.tokens))
        again = tokens.Store(list(store.tokens.values()), path, clock=clock)
        self.assertEqual(again.summary(store.tokens[tid])["usage"],
                         store.summary(store.tokens[tid])["usage"])
        self.assertEqual(again.summary(store.tokens[tid])["quota_used"], 7)

    def test_old_buckets_pruned_on_write(self):
        store, clock = make_store([tok()])
        use(store, "sk-a", 1, 1)
        clock.t += 31 * 24 * 3600 + 3600
        use(store, "sk-a", 1, 1)
        store.flush()
        tid = next(iter(store.tokens))
        self.assertEqual(len(json.loads(store.usage_path.read_text())[tid]["hours"]), 1)
        self.assertEqual(store.usage[tid]["requests"], 2)

    def test_deleted_token_usage_not_recreated(self):
        store, _ = make_store([tok()])
        ticket, _ = store.begin("sk-a", "POST", "/v1/x", "ip", "")
        store.set_tokens([])
        ticket.prompt = 5
        ticket.release()
        self.assertEqual(store.usage, {})
        self.assertEqual(store.inflight, {})
        self.assertEqual(len(store.requests()), 1)

    def test_rotation_keeps_usage(self):
        store, _ = make_store([tok()])
        use(store, "sk-a", 2, 3)
        rotated = dict(next(iter(store.tokens.values())), secret="sk-b")
        store.set_tokens([rotated])
        self.assertIsNone(store.lookup("sk-a"))
        self.assertEqual(store.summary(rotated)["usage"]["prompt_tokens"], 2)

    def test_tz_or_period_change_resets_quota_counter(self):
        store, _ = make_store([tok(quota={"period": "day", "tokens": 50})])
        use(store, "sk-a", 5)
        t = next(iter(store.tokens.values()))
        store.set_tokens([dict(t, quota={"period": "day", "tokens": 60})])
        self.assertEqual(store.summary(t)["quota_used"], 5)
        store.set_tokens([dict(t, tz="Europe/Madrid")])
        self.assertEqual(store.summary(store.tokens[t["id"]])["quota_used"], 0)

    def test_adding_a_daily_quota_keeps_todays_usage(self):
        store, _ = make_store([tok()])
        use(store, "sk-a", 5)
        t = next(iter(store.tokens.values()))
        store.set_tokens([dict(t, quota={"period": "day", "tokens": 50})])
        self.assertEqual(store.summary(store.tokens[t["id"]])["quota_used"], 5)

    def test_corrupt_usage_file_is_set_aside(self):
        helpers.reset_data_dir()
        (state.DATA_DIR / "usage.json").write_text("{")
        store = tokens.Store([tok()], state.DATA_DIR / "usage.json")
        self.assertEqual(store.usage, {})
        self.assertTrue((state.DATA_DIR / "usage.json.corrupt").exists())

    def test_buckets_and_log(self):
        store, clock = make_store([tok(), tok(sec="b")])
        use(store, "sk-a", 1, 2)
        clock.t += 3600
        use(store, "sk-b", 10, 20)
        clock.t += 1
        store.begin("sk-zzz", "GET", "/v1/" + "p" * 300, "ip", "")
        b = store.buckets(24)
        self.assertEqual(len(b), 24)
        self.assertEqual([x[1:] for x in b[-2:]], [[1, 1, 2], [1, 10, 20]])
        tid_a = store.lookup("sk-a")["id"]
        self.assertEqual(sum(x[1] for x in store.buckets(24, tid_a)), 1)
        log = store.requests()
        self.assertEqual(log[0]["token_id"], None)
        self.assertEqual(len(log[0]["path"]), 200)
        self.assertEqual([r["token_id"] for r in store.requests(tid_a)], [tid_a])


class MeterTest(unittest.TestCase):
    def run_sse(self, chunks, drop):
        m = tokens.SSEMeter(drop)
        out = [e for c in chunks for e in m.feed(c)]
        tail = m.close()
        return m, out + ([tail] if tail else [])

    def test_lf_and_crlf_events_and_drop(self):
        ev = [b'data: {"choices":[{"delta":{"content":"a"}}]}', b"data: {\"choices\":[],\"usage\":"
              b"{\"prompt_tokens\":7,\"completion_tokens\":2}}", b"data: [DONE]"]
        for sep in (b"\n\n", b"\r\n\r\n", b"\r\r"):
            stream = sep.join(ev) + sep
            chunks = [stream[i:i + 5] for i in range(0, len(stream), 5)]
            m, out = self.run_sse(chunks, drop=True)
            self.assertEqual(out, [ev[0] + sep, ev[2] + sep])
            self.assertEqual(m.usage, (7, 2))
            m, out = self.run_sse(chunks, drop=False)
            self.assertEqual(b"".join(out), stream)

    def test_responses_api_usage(self):
        ev = b'event: response.completed\ndata: {"type":"response.completed","response":' \
             b'{"usage":{"input_tokens":3,"output_tokens":4}}}\n\n'
        m, out = self.run_sse([ev], drop=False)
        self.assertEqual((m.usage, out), ((3, 4), [ev]))

    def test_oversized_event_goes_raw(self):
        big = b"data: " + b"x" * (2 << 20)
        m, out = self.run_sse([big[i:i + 65536] for i in range(0, len(big), 65536)] + [b"\n\n"], True)
        self.assertEqual(b"".join(out), big + b"\n\n")
        self.assertTrue(m.raw)
        self.assertIsNone(m.usage)

    def test_raw_mode_keeps_counting_events(self):
        big = b"data: " + b"x" * (2 << 20)
        m, _ = self.run_sse([big, b"\n\n"] + [b'data: {"choices":[]}\n\n'] * 50, True)
        self.assertTrue(m.raw)
        self.assertEqual(m.events, 50)

    def test_deeply_nested_event_is_forwarded(self):
        ev = [b'data: {"choices":[]}\n\n', b"data: " + b"[" * 200000 + b"\n\n", b"data: [DONE]\n\n"]
        m, out = self.run_sse([b"".join(ev)], True)
        self.assertEqual(out, ev)

    def test_bad_usage_values_are_missing(self):
        for u in ({"prompt_tokens": -1}, {"prompt_tokens": 1.5}, {"prompt_tokens": True}, {}, None):
            self.assertIsNone(tokens.norm_usage(u))
        self.assertEqual(tokens.norm_usage({"completion_tokens": 4}), (0, 4))

    def test_json_meter(self):
        m = tokens.JSONMeter()
        m.feed(b'{"usage": {"prompt_tokens": 5, "completion_tokens": 6}}')
        self.assertEqual(m.usage, (5, 6))
        m = tokens.JSONMeter()
        body = b'{"x":"' + b"y" * (9 << 20) + b'","usage":{"prompt_tokens":1,"completion_tokens":2}}'
        for i in range(0, len(body), 1 << 20):
            m.feed(body[i:i + (1 << 20)])
        self.assertEqual(m.usage, (1, 2))


if __name__ == "__main__":
    unittest.main()

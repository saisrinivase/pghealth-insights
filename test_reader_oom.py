import json
import unittest
from reader_oom import analyze, identify, render
from oom import ts

START="2026-01-01T00:00:00Z"
END="2026-01-01T00:15:00Z"
def evt(time,stream,message):
    return {"timestamp":int(ts(time).timestamp()*1000),"logStreamName":stream,"message":message}
def log(time,body,stream="pg-reader"):
    return evt(time,stream,"2026-01-01 UTC:demo:[123]: "+body)
def em(time,instance="reader",stream="resource"):
    return evt(time,stream,json.dumps({"instanceID":instance,"instanceResourceID":"resource","timestamp":time,
        "memory":{"free":1234,"total":2097152},"swap":{"free":0},"processList":[{"id":123,"rss":1048576,"name":"SENSITIVE"},{"id":77,"rss":2097152}]}))
def run(pg=(),os=()):
    return analyze({"events":list(pg)},{"events":list(os)},"pg-reader","resource","reader",START,END)

class TestReaderIncident(unittest.TestCase):
    def test_correlated(self):
        r=run([log("2026-01-01T00:05:00Z","ERROR: out of memory"),
               log("2026-01-01T00:05:45Z","LOG: all server processes terminated; reinitializing")],
              [em("2026-01-01T00:04:30Z"),em("2026-01-01T00:06:30Z")])
        self.assertEqual(r["severity"],"CRITICAL")
        self.assertEqual(r["process_candidates"][0]["pid"],123)
        self.assertEqual(r["process_candidates"][0]["seconds_before_anchor"],30)
        self.assertNotIn("SENSITIVE",json.dumps(r))
        self.assertIn("CRITICAL",render(r))
    def test_wrong_reader(self):
        r=run([log("2026-01-01T00:05:00Z","ERROR: out of memory","pg-writer")],
              [em("2026-01-01T00:04:30Z","writer")])
        self.assertEqual(r["severity"],"UNKNOWN")
        self.assertEqual(r["coverage"]["enhanced_monitoring_samples"],0)
    def test_no_false_keyword(self):
        self.assertIsNone(identify("LOG: statement: SELECT 'out of memory'"))
        self.assertIsNone(identify("STATEMENT: SELECT 'ERROR: out of memory'"))
    def test_sigkill_not_oom(self):
        r=run([log("2026-01-01T00:05:00Z","LOG: server process (PID 555) was terminated by signal 9: Killed")])
        self.assertEqual(r["severity"],"HIGH")
        self.assertEqual(r["markers"][0]["pid"],555)
        self.assertIn("not established",r["finding"])
    def test_restart_without_oom(self):
        self.assertEqual(run([log("2026-01-01T00:05:00Z","LOG: database system is ready to accept read-only connections")])["severity"],"REVIEW")
    def test_oom_without_recovery(self):
        self.assertEqual(run([log("2026-01-01T00:05:00Z","ERROR: out of memory")])["severity"],"HIGH")
    def test_empty_unknown(self):
        self.assertEqual(run()["severity"],"UNKNOWN")
    def test_truncated_rejected(self):
        with self.assertRaises(ValueError):
            analyze({"events":[],"nextToken":"more"},{"events":[]},"pg-reader","resource","reader",START,END)

if __name__=="__main__":
    unittest.main()

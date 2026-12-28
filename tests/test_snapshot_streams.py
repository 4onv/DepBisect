import contextlib
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from depbisect import lockfiles
from depbisect.__main__ import main
from depbisect.core import Outcome

ROOT = Path(__file__).resolve().parent.parent
UV = ROOT / 'tests' / 'fixtures' / 'good.uv.lock'
RAW = b'\xef\xbb\xbfExample==1.0\r\n'


class SnapshotStreamTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.path = self.directory / 'other.txt'
        self.path.write_text('example==1.0.0\n', encoding='utf-8')

    def command(self, *args, data=RAW, cwd=ROOT):
        return subprocess.run([sys.executable, '-B', '-m', 'depbisect', *map(str, args)],
                              cwd=cwd, input=data, capture_output=True, check=False)

    def assert_success(self, result):
        self.assertEqual(result.returncode, 0, result.stderr.decode())

    def test_validate_hashes_exact_flat_bytes(self):
        result = self.command('validate', '-', '--input-format', 'flat', '--json')
        self.assert_success(result)
        report = json.loads(result.stdout)
        self.assertEqual(report['snapshot_sha256'], hashlib.sha256(RAW).hexdigest())
        self.assertEqual(report['snapshot']['packages'], 1)
        self.assertEqual(report['snapshot']['format'], 'flat')

    def test_diff_both_stream_positions_and_pep440(self):
        for pair, override, before, after in (
            (('-', self.path), '--good-format', '1.0', '1.0.0'),
            ((self.path, '-'), '--bad-format', '1.0.0', '1.0'),
        ):
            result = self.command('diff', *pair, override, 'flat', '--json')
            self.assert_success(result)
            self.assertEqual(json.loads(result.stdout), [dict(name='example', before=before, after=after)])
            try:
                import packaging.version
            except ImportError:
                continue
            result = self.command('diff', *pair, override, 'flat', '--pep440', '--fail-on-changes', '--json')
            self.assert_success(result)
            self.assertEqual(json.loads(result.stdout), [])

    def test_literal_dash_path(self):
        # Run in a temporary working directory without changing the repo itself.
        # Import the real CLI from this test process and verify the sentinel is not read.
        (self.directory / '-').write_bytes(RAW)
        import os
        old = Path.cwd()
        try:
            os.chdir(self.directory)
            output = io.StringIO()
            with patch('sys.stdin', None), contextlib.redirect_stdout(output):
                self.assertEqual(main(['validate', './-', '--json']), 0)
            self.assertEqual(json.loads(output.getvalue())['snapshot_sha256'], hashlib.sha256(RAW).hexdigest())
        finally:
            os.chdir(old)

    def test_format_rejections_do_not_consume_stdin(self):
        class NeverRead:
            @property
            def buffer(self):
                raise AssertionError('stdin was opened for an invalid command')

        for args in (
            ['diff', '-', '-', '--input-format', 'flat'],
            ['diff', '-', str(self.path)],
            ['diff', str(self.path), '-', '--good-format', 'flat'],
            ['validate', '-'],
        ):
            with self.subTest(args=args), patch('sys.stdin', NeverRead()), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    main(args)
                self.assertEqual(error.exception.code, 2)

    def test_malformed_input_and_json_diagnostic(self):
        result = self.command('diff', '-', self.path, '--input-format', 'flat', '--json-errors', data=b'foo>=1\n')
        self.assertEqual(result.returncode, 2)
        report = json.loads(result.stdout)['error']
        self.assertEqual(report['category'], 'snapshot')
        self.assertIn('<stdin>:1:', report['message'])
        invalid = self.command('validate', '-', '--input-format', 'flat', data=b'\xff')
        self.assertEqual(invalid.returncode, 2)

    @unittest.skipUnless(lockfiles.tomllib, 'uv requires Python 3.11+')
    def test_uv_stream_all_static_commands(self):
        payload = UV.read_bytes()
        validated = self.command('validate', '-', '--input-format', 'uv', '--json', data=payload)
        self.assert_success(validated)
        self.assertEqual(json.loads(validated.stdout)['snapshot_sha256'], hashlib.sha256(payload).hexdigest())
        compared = self.command('diff', UV, '-', '--bad-format', 'uv', '--json', data=payload)
        self.assert_success(compared)
        self.assertEqual(json.loads(compared.stdout), [])
        explained = self.command('explain', '-', 'idna', data=payload)
        self.assert_success(explained)
        self.assertIn('idna', explained.stdout.decode())
        target = self.directory / 'export.txt'
        exported = self.command('export-pins', '-', '-o', target, data=payload)
        self.assert_success(exported)
        self.assertIn(b'idna==3.10\n', target.read_bytes())
        malformed = self.command('validate', '-', '--input-format', 'uv', data=b'version=[')
        self.assertEqual(malformed.returncode, 2)
        self.assertIn(b'<stdin>', malformed.stderr)

    def test_execution_report_digest(self):
        self.path.write_text('example==2\n', encoding='utf-8')
        opts = ['--input-format', 'flat', '--project', str(self.directory), '--wheelhouse', str(self.directory),
                '--execute', '--json', '--test', 'python']
        for argv in (['probe', '-'], ['bisect', '-', str(self.path)], ['bisect', str(self.path), '-']):
            def runner(changes):
                return (Outcome.FAIL if changes else Outcome.PASS, 'controlled test result')
            stream = io.TextIOWrapper(io.BytesIO(RAW))
            output = io.StringIO()
            with patch('sys.stdin', stream), patch('depbisect.__main__.Runner', return_value=runner), contextlib.redirect_stdout(output):
                code = main([*argv, *opts])
            self.assertEqual(code, 0)
            inputs = json.loads(output.getvalue())['inputs']
            key = 'snapshot_sha256' if argv[0] == 'probe' else ('good_sha256' if argv[1] == '-' else 'bad_sha256')
            self.assertEqual(inputs[key], hashlib.sha256(RAW).hexdigest())

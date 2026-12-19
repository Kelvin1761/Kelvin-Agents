"""Synthetic source metadata only; no actual archives."""
import contextlib
import copy
import hashlib
import io
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import prior_outcomes as prior
import strict_outcomes as strict
import dns_outcomes as dns


class CaptureSelectionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir='/private/tmp')
        self.root=Path(self.temp.name)
        self.meta=self.root/'meta.json';self.meta.write_text('{}')
        raw=b'synthetic';sha=hashlib.sha256(raw).hexdigest()
        self.entries=[]
        for i in range(118):
            name=f'{i}.zip';(self.root/name).write_bytes(raw)
            self.entries.append({'file':name,'sha256':sha,'captured_at':'2026-11-02T00:00:00Z',
                'url':f'https://www.racingqueensland.com.au/RacingFile.ashx?path=/Sectional/20261101_{i}.zip'})
        self.sources=patch.object(prior,'sources',side_effect=lambda _:iter(self.entries))
        self.events=patch.object(prior,'verified_events',return_value=iter(()))
        self.sources.start();self.events.start()
        self.addCleanup(self.sources.stop);self.addCleanup(self.events.stop)
        self.addCleanup(self.temp.cleanup)

    def collect(self, **kwargs):
        return prior.collect(self.meta,self.root,**kwargs)

    def test_order_independent_and_matched_status(self):
        a=self.collect()
        self.assertEqual(a['capture_digest_status'],'measured_unverified')
        self.entries.reverse()
        b=self.collect(expect_capture_sha256=a['selection_capture_sha256'])
        self.assertEqual(a['selection_capture_sha256'],b['selection_capture_sha256'])
        self.assertEqual(a['source_selection_sha256'],b['source_selection_sha256'])
        self.assertEqual(b['capture_digest_status'],'matched_expected')
        self.assertEqual(a['rows'],b['rows'])
        self.assertEqual(a['counts'],b['counts'])

    def test_each_capture_selection_field_and_missing_time(self):
        original=self.collect()
        for kind in ('capture','missing','null','url','day','filename','ziphash'):
            with self.subTest(kind=kind):
                saved=copy.deepcopy(self.entries)
                entry=self.entries[0]
                if kind=='capture':entry['captured_at']='2026-11-03T00:00:00Z'
                if kind=='missing':entry.pop('captured_at')
                if kind=='null':entry['captured_at']=None
                if kind=='url':entry['url']=entry['url'].replace('_0.zip','_other.zip')
                if kind=='day':entry['url']=entry['url'].replace('20261101','20261102')
                if kind=='filename':
                    entry['file']='renamed.zip';(self.root/'renamed.zip').write_bytes(b'synthetic')
                if kind=='ziphash':
                    (self.root/entry['file']).write_bytes(b'other');entry['sha256']=hashlib.sha256(b'other').hexdigest()
                try:
                    changed=self.collect()
                    self.assertNotEqual(original['selection_capture_sha256'],changed['selection_capture_sha256'])
                    if kind in ('capture','missing','null','url'):
                        self.assertEqual(original['source_selection_sha256'],changed['source_selection_sha256'])
                finally:
                    self.entries[:]=saved
                    (self.root/'0.zip').write_bytes(b'synthetic')

    def test_mismatch_aborts_every_cli_before_output(self):
        for module in (prior,strict,dns):
            with self.subTest(module=module.__name__):
                output=self.root/(module.__name__+'.json')
                args=[module.__name__,'--metadata',str(self.meta),'--source-root',str(self.root),
                      '--out',str(output),'--expect-capture-sha256','0'*64]
                with patch.object(sys,'argv',args),contextlib.redirect_stdout(io.StringIO()):
                    with self.assertRaisesRegex(ValueError,'digest mismatch'):module.main()
                self.assertFalse(output.exists())

    def test_guard_propagates_through_other_collectors(self):
        digest=self.collect()['selection_capture_sha256']
        for module in (strict,dns):
            result=module.audit(self.meta,self.root,expect_capture_sha256=digest)
            self.assertEqual(result['selection_capture_sha256'],digest)
            self.assertEqual(result['capture_digest_status'],'matched_expected')
            with self.assertRaisesRegex(ValueError,'digest mismatch'):
                module.audit(self.meta,self.root,expect_capture_sha256='0'*64)

if __name__=='__main__':unittest.main()

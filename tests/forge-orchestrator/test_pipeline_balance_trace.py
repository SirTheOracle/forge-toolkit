"""SIMULATED pipeline traces against the real decision and checkpoint code."""
import json
from pathlib import Path
import tempfile
import unittest

from test_forge_author import AuthorSeriesTest, git, oid
from test_routing_decide import decide, routing


class PipelineTrace(unittest.TestCase):
    def record(self, stage, **inputs):
        record = decide(stage, **inputs)
        self.assertEqual(record['status'], 'selected')
        self.assertEqual(routing.decide(**record['replay']), record)
        return record

    def test_default_build_lands_author_tree_and_retains_qa_findings(self):
        fixture = AuthorSeriesTest(methodName='test_scratch')
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        history = {'proposal_provider': 'claude', 'dispatched': []}
        selected = {}
        stages = ['review', 'incorporate', 'implementation', 'impl-review', 'coding-author', 'coding',
                  'qa', 'qa-fix-author', 'qa-fix', 'qa-retry', 'verify']
        for index, stage in enumerate(stages):
            value = self.record(stage, history=history, cursor=stages[index + 1:])
            worker = selected[stage] = value['selected']
            history['dispatched'] = history['dispatched'] + [{'worker': worker, 'cost': value['cost']}]
            if stage == 'implementation':
                history['prior_workers'] = {'implementation': worker}
            elif stage.endswith('-author'):
                author = 'delivery-' + f'{index + 1:032x}'
                fixture.author = author
                fixture.series.prepare('forge', '12', 'slug', stage, worker, author)
                tree = fixture.series.work / author / 'tree'
                (tree / 'change').write_bytes(stage.encode())
                fixture.series.checkpoint(1)
                fixture.series.materialize('slug', stage, author, 'DONE')
            elif stage in {'coding', 'qa-fix'}:
                integ = 'delivery-' + f'{index + 1:032x}'
                fixture.series.attach_integrator('slug', integ, worker)
                fixture.series.landing('slug', integ, 'apply')
                series = json.loads(fixture.series.artifact('slug', 'author-series.yml').read_text())
                git(fixture.root, 'add', '--', *series['files'])
                message = (f'Integrate\n\nForge-Authored-By: {series["worker"]}\n'
                           f'Forge-Author-Delivery: {author}\nForge-Author-Tree: {series["tree"]}\n'
                           'Forge-Author-Groups: 1..1')
                git(fixture.root, 'commit', '-qm', message)
                self.assertEqual(oid(fixture.root, 'HEAD^{tree}'), series['tree'])
                fixture.series.finish_integration('slug', stage, integ, worker, 'DONE', oid(fixture.root, 'HEAD'), '')
                history['contributors'] = json.loads(fixture.series.artifact('slug', 'contributors.yml').read_text())['workers']
            elif stage in {'qa', 'qa-retry'}:
                self.assertNotIn(worker, history['contributors'])
                history['latest_qa'] = worker
                qa = fixture.root / '.dev/qa/slug'
                qa.mkdir(parents=True, exist_ok=True)
                if stage == 'qa':
                    (qa / 'issues.md').write_text('MAJOR previous issue\n')
                else:
                    from test_routing_decide import assets
                    assets.snapshot_findings(fixture.root, 'slug', stage)
                    self.assertEqual((qa / 'prior-issues.md').read_text(), 'MAJOR previous issue\n')
        self.assertEqual(selected['coding-author'], 'codex-b')
        self.assertEqual(selected['coding'], 'claude-sonnet')
        self.assertNotEqual(selected['verify'], selected['qa-retry'])

    def test_full_and_quick_fix_eligibility_and_retry_snapshot(self):
        full = self.record('fix-plan-review', cursor=['fix-code', 'fix-qa'],
                           history={'prior_workers': {'fix-plan': 'claude-opus'}})
        self.assertEqual(full['selected'], 'codex-a')
        history = {'pipeline': 'fix-quick', 'dispatched': [{'worker': 'codex-a', 'cost': 20}]}
        quick = self.record('fix-code-author', history=history)
        self.assertEqual((quick['selected'], quick['reason']), ('codex-a', 'quick-author-pin'))
        timed_out = self.record('fix-code-author', history=history | {'author_wait_expired': True},
                                observations={'codex-a': {'busy': True}})
        self.assertEqual((timed_out['dispatch_stage'], timed_out['reason']), ('fix-code', 'author-fallback:peer-busy-timeout'))
        retry = self.record('fix-qa-retry', mode='handoff', history={
            'contributors': ['codex-a'], 'handoff_worker': 'claude-opus', 'handoff_from': 'prior-delivery'})
        self.assertEqual(retry['selected'], 'claude-opus')
        self.assertTrue(retry['reason'].startswith('handoff-self:'))
        with tempfile.TemporaryDirectory() as tmp:
            from test_routing_decide import assets
            root = Path(tmp).resolve()
            qa = root / '.dev/qa/slug'
            qa.mkdir(parents=True)
            (qa / 'fix-issues.md').write_text('MAJOR fix issue\n')
            assets.snapshot_findings(root, 'slug', 'fix-qa-retry')
            self.assertEqual((qa / 'prior-fix-issues.md').read_text(), 'MAJOR fix issue\n')

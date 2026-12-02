"""Release-note history and publication guards, with no external writes."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts/release' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


notes = load('generate_release_notes')
version = load('compute_release')
reuse = load('reuse_inputs')
REPO = 'example/installer'
TOKEN = 'test-token'


class ReleaseNotesTests(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(['git', '-C', self.tmp.name, *args], text=True,
                                       stderr=subprocess.PIPE)

    def commit(self, message):
        self.git('commit', '--allow-empty', '-m', message)
        return self.git('rev-parse', 'HEAD').strip()

    def tag(self, name, ref='HEAD'):
        self.git('tag', '-a', name, ref, '-m', name)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.git('init', '-b', 'main')
        self.git('config', 'user.email', 'fixture@example.invalid')
        self.git('config', 'user.name', 'Fixture')
        self.root = self.commit('chore: initialize')
        self.old = self.commit('feat: already published')
        self.tag('v0.7.0')
        self.git('switch', '-c', 'feature/compat')
        self.compat = self.commit('feat: shipped Sysbox Compat #21')
        self.git('switch', 'main')
        self.git('merge', '--no-ff', 'feature/compat', '-m', 'feat: merge title must not appear')
        self.unpublished = self.git('rev-parse', 'HEAD').strip()
        self.tag('v0.8.0')
        self.tip = self.commit('feat: generated squash title must not appear')
        self.tag('v0.8.1')
        self.git('branch', 'elsewhere', self.root)
        self.git('switch', 'elsewhere')
        self.unrelated = self.commit('fix: unrelated branch')
        self.tag('v2.0.0')
        self.git('switch', 'main')
        git_patch = mock.patch.object(notes, 'run_git', side_effect=self.git)
        git_patch.start()
        self.addCleanup(git_patch.stop)

    def publication(self, tag, *, draft=False, prerelease=False, asset_state='uploaded'):
        return dict(tag_name=tag, draft=draft, prerelease=prerelease, assets=[
            dict(name='release-images.json', state=asset_state)] if asset_state else [])

    def pr(self, sha):
        return {'number': 24, 'merged_at': '2026-12-03', 'merged': True, 'commits': 1,
                'merge_commit_sha': sha, 'html_url': f'https://github.com/{REPO}/pull/24',
                'base': {'ref': 'main', 'repo': {'full_name': REPO}}}

    def test_completed_base_is_nearest_first_parent_not_api_order_or_highest_tag(self):
        self.tag('v0.6.9', self.root)
        self.tag('v9.9.0', self.compat)
        releases = [self.publication('v0.6.9'), self.publication('v9.9.0'),
                    self.publication('v0.7.0'), self.publication('v2.0.0'),
                    self.publication('v0.8.0', asset_state=None), self.publication('v0.8.1')]
        with mock.patch.object(notes, 'api_items', return_value=iter(releases)):
            self.assertEqual(notes.completed_release_base(REPO, self.tip, TOKEN), 'v0.7.0')
        for kwargs in ({'draft': True}, {'prerelease': True}, {'asset_state': 'starter'}):
            with self.subTest(kwargs=kwargs), mock.patch.object(
                    notes, 'api_items', return_value=iter([self.publication('v0.8.0', **kwargs)])):
                self.assertEqual(notes.completed_release_base(REPO, self.tip, TOKEN), '')
        with mock.patch.object(notes, 'api_items', return_value=iter([self.publication('v0.8.0')])):
            self.assertEqual(notes.completed_release_base(REPO, self.tip, TOKEN), 'v0.8.0')

    def test_workflow_notes_include_unpublished_merge_and_original_squash_commits(self):
        original = self.pr(self.tip)

        def items(repo, path, token):
            records = {'releases': [self.publication('v0.7.0')],
                       'pulls/24/commits': [dict(sha='a'*40, parents=[{}],
                                                 commit={'message': 'fix: configure publish store #23\n\nFix CD'})]}
            return iter(records[path])

        output = Path(self.tmp.name) / 'notes.md'
        with mock.patch.object(notes, 'api_items', side_effect=items), \
             mock.patch.object(notes, 'api_get_json', return_value=original), \
             mock.patch.object(notes, 'associated_pr', return_value=None), \
             mock.patch.dict(os.environ, {'GITHUB_TOKEN': TOKEN}), \
             mock.patch.object(sys, 'argv', ['notes', '--repo', REPO, '--target', self.tip,
                                              '--base-ref', 'main', '--pr-number', '24', '--output', str(output)]):
            notes.main()
        body = output.read_text()
        self.assertIn(f'Range: `v0.7.0..{self.tip}`', body)
        self.assertIn('shipped Sysbox Compat', body)
        self.assertIn('configure publish store', body)
        for text in ('already published', 'unrelated branch', 'generated squash title', 'merge title'):
            self.assertNotIn(text, body)
        with mock.patch.object(version, 'run_git', side_effect=self.git):
            self.assertEqual(version.previous_tag_for_merge(self.tip), 'v0.8.0')
        self.assertEqual(version.compute_next_tag('v0.8.0', 'patch'), 'v0.8.1')

    def test_historical_squash_is_expanded_and_no_release_includes_root_history(self):
        newest = self.commit('fix: next PR')
        pr = self.pr(self.tip)
        real = dict(sha='a'*40, parents=[{}], commit={'message': 'fix: recovered historical note'})
        def items(repo, path, token):
            return iter({f'commits/{self.tip}/pulls': [pr], 'pulls/24/commits': [real]}.get(path, []))
        with mock.patch.object(notes, 'api_items', side_effect=items), \
             mock.patch.object(notes, 'api_get_json', return_value=pr):
            entries = notes.interval_entries(REPO, 'main', '', newest, TOKEN, None)
        subjects = [entry['subject'] for entry in entries]
        self.assertEqual(subjects, ['chore: initialize', 'feat: already published',
                                    'feat: shipped Sysbox Compat #21', 'fix: recovered historical note',
                                    'fix: next PR'])

    def test_required_api_failure_identity_and_partial_pr_history_fail_closed(self):
        with mock.patch.object(notes, 'api_items', side_effect=notes.urllib.error.URLError('offline')):
            with self.assertRaises(notes.urllib.error.URLError):
                notes.completed_release_base(REPO, self.tip, TOKEN)
        with mock.patch.object(notes, 'api_get_json', return_value=self.pr(self.old)):
            with self.assertRaisesRegex(RuntimeError, 'does not match'):
                notes.interval_entries(REPO, 'main', 'v0.7.0', self.tip, TOKEN, '24')
        with mock.patch.object(notes, 'api_get_json', return_value=self.pr(self.tip)), \
             mock.patch.object(notes, 'api_items', return_value=iter([])):
            with self.assertRaisesRegex(RuntimeError, 'incomplete original commits'):
                notes.interval_entries(REPO, 'main', 'v0.7.0', self.tip, TOKEN, '24')

    def test_eligible_completed_release_can_be_on_later_api_page(self):
        first = ([], {'link': '<https://api.github.com/page2>; rel="next"'})
        second = ([self.publication('v0.7.0')], {})
        with mock.patch.object(notes, 'api_get_json_with_headers', side_effect=[first, second]):
            self.assertEqual(notes.completed_release_base(REPO, self.tip, TOKEN), 'v0.7.0')

    def test_historical_pr_lookup_error_and_ambiguity_do_not_use_local_subject(self):
        pr = self.pr(self.tip)
        with mock.patch.object(notes, 'api_items', side_effect=notes.urllib.error.URLError('offline')):
            with self.assertRaises(notes.urllib.error.URLError):
                notes.interval_entries(REPO, 'main', 'v0.8.0', self.tip, TOKEN, None)
        with mock.patch.object(notes, 'api_items', return_value=iter([pr, dict(pr, number=26)])):
            with self.assertRaisesRegex(RuntimeError, 'ambiguous merged PR'):
                notes.interval_entries(REPO, 'main', 'v0.8.0', self.tip, TOKEN, None)

    def test_no_prior_release_cli_writes_target_and_full_history(self):
        output = Path(self.tmp.name) / 'first-release.md'
        with mock.patch.object(notes, 'api_items', side_effect=lambda *args: iter([])), \
             mock.patch.object(notes, 'associated_pr', return_value=None), \
             mock.patch.dict(os.environ, {'GITHUB_TOKEN': TOKEN}), \
             mock.patch.object(sys, 'argv', ['notes', '--repo', REPO, '--target', self.unpublished,
                                              '--base-ref', 'main', '--output', str(output)]):
            notes.main()
        body = output.read_text()
        self.assertIn(f'Target: `{self.unpublished}`', body)
        self.assertIn('already published', body)
        self.assertIn('shipped Sysbox Compat', body)
        self.assertNotIn('Range:', body)

    def test_rebased_messages_are_not_repeated_when_using_original_pr_commits(self):
        parent = self.commit('fix: original first')
        target = self.commit('fix: original second')
        pr = dict(self.pr(target), commits=2)

        def items(repo, path, token):
            if path == 'pulls/24/commits':
                return iter([dict(sha='a'*40, parents=[{}], commit={'message': 'fix: original first'}),
                             dict(sha='b'*40, parents=[{}], commit={'message': 'fix: original second'})])
            return iter([])

        with mock.patch.object(notes, 'api_items', side_effect=items), \
             mock.patch.object(notes, 'api_get_json', return_value=pr):
            entries = notes.interval_entries(REPO, 'main', 'v0.8.1', target, TOKEN, '24')
        self.assertEqual([entry['sha'] for entry in entries], ['a'*40, 'b'*40])
        self.assertNotIn(parent, [entry['sha'] for entry in entries])


class PublicationOrderingTests(unittest.TestCase):
    def test_workflow_checks_notes_and_isolated_store_before_all_publication_paths(self):
        workflow = (ROOT / '.github/workflows/release-native.yml').read_text().split('  publish:\n', 1)[1]
        steps = ['Generate release notes before publication', 'uses: ./.github/actions/setup-release-docker',
                 'Reuse original release inputs on rerun', 'Combine and load exact original native archives',
                 'Check publication prerequisites before staging', 'Retain original archives and corresponding sources',
                 'Make matching sources public before every binary push', 'Publish and require anonymous pull']
        self.assertEqual([workflow.index(step) for step in steps], sorted(workflow.index(step) for step in steps))
        self.assertIn("if: needs.metadata.outputs.completed != 'true'", workflow)
        self.assertIn('--expect-completed "$EXPECT_COMPLETED"', workflow)
        self.assertNotIn('--previous-tag', workflow)
        action = (ROOT / '.github/actions/setup-release-docker/action.yml').read_text()
        self.assertIn('version: v29.10.1', action)
        self.assertIn('"containerd-snapshotter":false', action)
        self.assertIn('"bridge":"none","iptables":false,"ip6tables":false', action)
        self.assertLess(action.index('DOCKER_CONFIG='), action.index('uses: docker/setup-docker-action'))
        self.assertIn('require_classic_store()', action)
        tests = (ROOT / '.github/workflows/test.yml').read_text()
        self.assertIn('uses: ./.github/actions/setup-release-docker', tests)
        self.assertIn('docker load', tests)

    def test_changed_completion_state_stops_before_docker_or_download(self):
        for expected, assets in [('true', ['images.json']), ('false', ['images.json', 'release-images.json'])]:
            with self.subTest(expected=expected), \
                 mock.patch.object(sys, 'argv', ['reuse', '--tag', 'v0.8.1', '--expect-completed', expected]), \
                 mock.patch.dict(os.environ, {'GITHUB_REPOSITORY': REPO}), \
                 mock.patch.object(reuse, 'find_release', return_value={'assets': [{'name': name} for name in assets]}), \
                 mock.patch.object(reuse.subprocess, 'run') as run, \
                 mock.patch.object(reuse, 'restore_images') as restore:
                with self.assertRaisesRegex(RuntimeError, 'completion state changed'):
                    reuse.main()
                run.assert_not_called()
                restore.assert_not_called()

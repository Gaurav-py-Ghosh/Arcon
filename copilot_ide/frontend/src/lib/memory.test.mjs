import { test } from 'node:test';
import assert from 'node:assert/strict';
import { deriveThreadTitle, normalizeProjectKey, mergeRecentProjectPaths } from './memory.ts';

test('deriveThreadTitle uses first user message line and truncates long prompts', () => {
  assert.equal(deriveThreadTitle([]), 'New chat');
  assert.equal(
    deriveThreadTitle([
      { role: 'assistant', content: 'Welcome' },
      { role: 'user', content: 'Refactor auth middleware\nInclude tests' },
    ]),
    'Refactor auth middleware',
  );
  const long = 'a'.repeat(80);
  const titled = deriveThreadTitle([{ role: 'user', content: long }]);
  assert.equal(titled.length, 61);
  assert.ok(titled.endsWith('…'));
});

test('normalizeProjectKey prefers github slug and normalizes local slashes', () => {
  assert.equal(normalizeProjectKey('/tmp/foo/', 'acme/api'), 'github:acme/api');
  assert.equal(normalizeProjectKey('C:\\code\\app\\'), 'C:/code/app');
  assert.equal(normalizeProjectKey('/home/dev/repo///'), '/home/dev/repo');
});

test('mergeRecentProjectPaths prioritizes local user repos and deduplicates', () => {
  const merged = mergeRecentProjectPaths(
    [
      { project_path: '/repos/alpha', kind: 'local' },
      { project_path: '/repos/gh-clone', kind: 'github' },
      { project_path: 'C:\\repos\\beta', kind: 'uploaded' },
    ],
    ['/repos/alpha', '/repos/gamma', 'C:/repos/beta'],
  );
  assert.deepEqual(merged, ['/repos/alpha', 'C:/repos/beta', '/repos/gamma']);
});

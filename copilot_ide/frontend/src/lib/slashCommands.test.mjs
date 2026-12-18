import { test } from 'node:test';
import assert from 'node:assert/strict';
import { resolveSlashInput } from './slashCommands.ts';

test('empty or whitespace input returns null', () => {
  assert.equal(resolveSlashInput(''), null);
  assert.equal(resolveSlashInput('   \n  '), null);
});

test('/gen and aliases navigate to /architect and carry optional prompt', () => {
  assert.deepEqual(resolveSlashInput('/gen'), {
    kind: 'navigate',
    href: '/architect',
    arcgenPrompt: undefined,
  });
  assert.deepEqual(resolveSlashInput('/gen event-driven ledger'), {
    kind: 'navigate',
    href: '/architect',
    arcgenPrompt: 'event-driven ledger',
  });
  assert.deepEqual(resolveSlashInput('/architect microservices'), {
    kind: 'navigate',
    href: '/architect',
    arcgenPrompt: 'microservices',
  });
});

test('/conf and aliases navigate to /conformance with optional encoded path', () => {
  assert.deepEqual(resolveSlashInput('/conf'), {
    kind: 'navigate',
    href: '/conformance',
  });
  assert.deepEqual(resolveSlashInput('/conf test_codebases/ecommerce_platform'), {
    kind: 'navigate',
    href: '/conformance?path=test_codebases%2Fecommerce_platform',
  });
  assert.deepEqual(resolveSlashInput('/audit .'), {
    kind: 'navigate',
    href: '/conformance?path=.',
  });
});

test('/edit and aliases navigate to /ide with optional file param', () => {
  assert.deepEqual(resolveSlashInput('/edit'), {
    kind: 'navigate',
    href: '/ide',
  });
  assert.deepEqual(resolveSlashInput('/edit /src/main.py'), {
    kind: 'navigate',
    href: '/ide?file=src%2Fmain.py',
  });
});

test('/discord, /eval, /ask, /home resolve to expected routes', () => {
  assert.deepEqual(resolveSlashInput('/discord'), { kind: 'navigate', href: '/discord' });
  assert.deepEqual(resolveSlashInput('/eval'), { kind: 'navigate', href: '/evaluation?eval=1' });
  assert.deepEqual(resolveSlashInput('/ask'), { kind: 'navigate', href: '/ask?eval=1' });
  assert.deepEqual(resolveSlashInput('/home'), { kind: 'navigate', href: '/' });
});

test('plain prompts route to /ide as agent_prompt', () => {
  assert.deepEqual(resolveSlashInput('refactor payment_rule.py to decouple presentation'), {
    kind: 'agent_prompt',
    href: '/ide',
    prompt: 'refactor payment_rule.py to decouple presentation',
  });
});

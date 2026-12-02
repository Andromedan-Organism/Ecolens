const test = require('node:test');
const assert = require('node:assert/strict');
const {
  attributionText,
  createSearchCoordinator,
  estimateAvoidedImpact,
  improvePromptBackend,
  inspectPrompt,
  licenseLabel,
  normalizeResults,
  processPromptBackend,
  searchBackend,
} = require('../core.js');

const sample = {
  id: 'image-1',
  title: 'Blue flower',
  thumbnail: 'https://example.test/thumb.jpg',
  image_url: 'https://example.test/image.jpg',
  source_url: 'https://example.test/source',
  creator: 'A. Artist',
  license: 'cc-by',
  license_version: '4.0',
  license_url: 'https://creativecommons.org/licenses/by/4.0/',
  attribution: 'Blue flower by A. Artist, CC BY 4.0',
  width: 1200,
  height: 800,
};

test('privacy warning catches known patterns and clearly limits its claim', () => {
  const flagged = inspectPrompt('Use contact me at sam@example.com');
  assert.equal(flagged.hasWarning, true);
  assert.match(flagged.message, /limited local check/i);

  const clean = inspectPrompt('A yellow flower in a glass vase');
  assert.equal(clean.hasWarning, false);
  assert.match(clean.message, /not a safety guarantee/i);
  assert.match(clean.message, /does not mean.*safe to share/i);
});

test('empty search result is reported as empty', async () => {
  const result = await searchBackend('flower', {
    coordinator: createSearchCoordinator(),
    backendUrl: 'https://api.example.test',
    fetchImpl: async () => ({ ok: true, json: async () => ({ results: [] }) }),
  });
  assert.deepEqual(result, {
    kind: 'empty',
    results: [],
    warnings: [],
    searchQueries: [],
    searchFilters: [],
  });
});

test('search preserves the backend query plan and style filters', async () => {
  const result = await searchBackend('vector illustration of a temple', {
    coordinator: createSearchCoordinator(),
    backendUrl: 'https://api.example.test',
    fetchImpl: async () => ({
      ok: true,
      json: async () => ({
        results: [sample],
        search_queries: ['vector illustration temple'],
        search_filters: ['Openverse category: illustration'],
      }),
    }),
  });

  assert.equal(result.kind, 'results');
  assert.deepEqual(result.searchQueries, ['vector illustration temple']);
  assert.deepEqual(result.searchFilters, ['Openverse category: illustration']);
});

test('API errors are surfaced as errors', async () => {
  const result = await searchBackend('flower', {
    coordinator: createSearchCoordinator(),
    backendUrl: 'https://api.example.test',
    fetchImpl: async () => ({ ok: false, status: 429 }),
  });
  assert.equal(result.kind, 'error');
  assert.match(result.message, /429/);
});

test('normalized result preserves direct license details and attribution', () => {
  const [result] = normalizeResults({ results: [sample] });
  assert.equal(result.license, 'cc-by');
  assert.equal(result.licenseVersion, '4.0');
  assert.equal(result.licenseUrl, sample.license_url);
  assert.equal(result.sourceUrl, sample.source_url);
  assert.equal(result.imageUrl, sample.image_url);
  assert.equal(result.source, 'Openverse');
  assert.equal(attributionText(result), sample.attribution);
  assert.equal(licenseLabel(result), 'CC BY 4.0');
});

test('impact estimate counts only whole confirmed reuses using the documented benchmark', () => {
  assert.deepEqual(estimateAvoidedImpact(2), {
    confirmedReuses: 2,
    energyWh: 5.814,
    co2eGrams: 1.7302464,
  });
  assert.equal(estimateAvoidedImpact(-1).confirmedReuses, 0);
  assert.equal(estimateAvoidedImpact(1.5).confirmedReuses, 0);
});

test('search sends the prompt to the configured EcoLens backend', async () => {
  let request;
  const result = await searchBackend('blue flower', {
    coordinator: createSearchCoordinator(),
    backendUrl: 'https://api.example.test/',
    fetchImpl: async (url, options) => {
      request = { url, options };
      return { ok: true, json: async () => ({ results: [sample] }) };
    },
  });

  assert.equal(request.url, 'https://api.example.test/api/search');
  assert.equal(request.options.method, 'POST');
  assert.deepEqual(JSON.parse(request.options.body), {
    query: 'blue flower',
    sources: ['openverse', 'wikimedia', 'clevelandart'],
  });
  assert.equal(result.kind, 'results');
});

test('prompt improvement sends the prompt to the configured EcoLens backend', async () => {
  let request;
  const expected = {
    intent: 'commonly_depicted',
    template_id: 'photorealistic',
    improved_prompt: 'Subject/request: a blue flower',
    should_search: true,
  };
  const result = await improvePromptBackend('a blue flower', {
    backendUrl: 'https://api.example.test/',
    fetchImpl: async (url, options) => {
      request = { url, options };
      return { ok: true, json: async () => expected };
    },
  });

  assert.equal(request.url, 'https://api.example.test/api/prompt/improve');
  assert.equal(request.options.method, 'POST');
  assert.deepEqual(JSON.parse(request.options.body), { prompt: 'a blue flower' });
  assert.equal(result.should_search, true);
});

test('prompt improvement API errors are surfaced', async () => {
  await assert.rejects(
    improvePromptBackend('a blue flower', {
      backendUrl: 'https://api.example.test',
      fetchImpl: async () => ({ ok: false, status: 503 }),
    }),
    /503/,
  );
});

test('missing deployed prompt-improvement endpoint explains how to restore it', async () => {
  await assert.rejects(
    improvePromptBackend('a blue flower', {
      backendUrl: 'https://api.example.test',
      fetchImpl: async () => ({ ok: false, status: 404 }),
    }),
    /not available.*Redeploy the latest backend from master on Render/i,
  );
});

test('personal/edit prompt improvement skips the source-search request', async () => {
  const requests = [];
  const response = await processPromptBackend('Edit this photo', {
    coordinator: createSearchCoordinator(),
    backendUrl: 'https://api.example.test',
    fetchImpl: async (url) => {
      requests.push(url);
      return {
        ok: true,
        json: async () => ({
          intent: 'personal_edit',
          template_id: 'edit_existing',
          improved_prompt: 'Subject/request: Edit this photo',
          should_search: false,
        }),
      };
    },
  });

  assert.equal(response.kind, 'prompt-only');
  assert.deepEqual(requests, ['https://api.example.test/api/prompt/improve']);
});

test('search-eligible prompts are improved before source search', async () => {
  const requests = [];
  const events = [];
  const response = await processPromptBackend('A blue flower', {
    coordinator: createSearchCoordinator(),
    backendUrl: 'https://api.example.test',
    fetchImpl: async (url) => {
      requests.push(url);
      return {
        ok: true,
        json: async () => (
          url.endsWith('/api/prompt/improve')
            ? { intent: 'commonly_depicted', should_search: true }
            : { results: [sample] }
        ),
      };
    },
    onImprovement: () => events.push('improved'),
  });

  assert.deepEqual(events, ['improved']);
  assert.deepEqual(requests, [
    'https://api.example.test/api/prompt/improve',
    'https://api.example.test/api/search',
  ]);
  assert.equal(response.kind, 'search');
  assert.equal(response.search.kind, 'results');
});

test('stale prompts do not start a source search', async () => {
  const requests = [];
  const response = await processPromptBackend('A blue flower', {
    coordinator: createSearchCoordinator(),
    backendUrl: 'https://api.example.test',
    isCurrent: () => false,
    fetchImpl: async (url) => {
      requests.push(url);
      return {
        ok: true,
        json: async () => ({ should_search: true }),
      };
    },
  });

  assert.equal(response.kind, 'stale');
  assert.deepEqual(requests, ['https://api.example.test/api/prompt/improve']);
});

test('selected sources are sent to the backend and included in query identity', async () => {
  const coordinator = createSearchCoordinator();
  const sentSources = [];
  const options = {
    coordinator,
    backendUrl: 'https://api.example.test',
    fetchImpl: async (_url, request) => {
      sentSources.push(JSON.parse(request.body).sources);
      return { ok: true, json: async () => ({ results: [sample] }) };
    },
  };

  await searchBackend('flower', { ...options, sources: ['wikimedia'] });
  await searchBackend('flower', { ...options, sources: ['openverse'] });

  assert.deepEqual(sentSources, [['wikimedia'], ['openverse']]);
});

test('duplicate in-flight queries coalesce and newer queries supersede older results', async () => {
  const coordinator = createSearchCoordinator();
  let finish;
  let calls = 0;
  const task = () => {
    calls += 1;
    return new Promise((resolve) => { finish = resolve; });
  };

  const first = coordinator.begin('flower', task);
  const duplicate = coordinator.begin('flower', task);
  assert.equal(first.id, duplicate.id);
  assert.equal(first.promise, duplicate.promise);
  await Promise.resolve();
  assert.equal(calls, 1);

  const newer = coordinator.begin('tree', async () => ({ results: [] }));
  assert.equal(coordinator.isCurrent(first.id), false);
  assert.equal(coordinator.isCurrent(newer.id), true);
  finish({ results: [] });
  await first.promise;
});

test('overlapping API searches ignore a stale response', async () => {
  const coordinator = createSearchCoordinator();
  const pending = new Map();
  const fetchImpl = (_requestUrl, options) => {
    const query = JSON.parse(options.body).query;
    return new Promise((resolve) => pending.set(query, resolve));
  };
  const common = { coordinator, fetchImpl, backendUrl: 'https://api.example.test' };
  const oldSearch = searchBackend('older prompt', common);
  await Promise.resolve();
  const latestSearch = searchBackend('latest prompt', common);
  await Promise.resolve();

  pending.get('latest prompt')({ ok: true, json: async () => ({ results: [sample] }) });
  assert.equal((await latestSearch).kind, 'results');
  pending.get('older prompt')({ ok: true, json: async () => ({ results: [sample] }) });
  assert.equal((await oldSearch).kind, 'stale');
});

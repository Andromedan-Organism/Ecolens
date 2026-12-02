const $ = (id) => document.getElementById(id);
const promptBox = $('prompt');
const searchButton = $('search');
const resultsContainer = $('results');
const comparison = $('comparison');
const promptImprovementPanel = $('prompt-improvement');
const improvedPrompt = $('improved-prompt');
const BACKEND_URL = 'https://ecolens-8mvu.onrender.com';
const coordinator = EcoLensCore.createSearchCoordinator();
const sourceInputs = [...document.querySelectorAll('input[name="source"]')];
const availableSources = sourceInputs.map((input) => input.value);
const sourcePreferenceKey = 'preferredSources';
const impactStatsKey = 'impactStats';
const panelStateKey = 'panelState';
let selectedSources = [...availableSources];
let sourcePreferencesReady = false;
let restoringPanelState = false;
let panelStateSaveTimer;
let confirmedReuses = 0;
let impactSaveQueue = Promise.resolve();
let displayedResults = [];
let selectedIds = new Set();
let promptRequestId = 0;
let lastImprovement = null;
let searchInProgress = false;
let loadingNoticeTimer;

function updateImpactSummary() {
  const estimate = EcoLensCore.estimateAvoidedImpact(confirmedReuses);
  $('reuse-count').textContent = String(estimate.confirmedReuses);
  $('energy-estimate').textContent = `${estimate.energyWh.toFixed(1)} Wh`;
  $('carbon-estimate').textContent = `${estimate.co2eGrams.toFixed(1)} g`;
}

function updatePrivacy() {
  const result = EcoLensCore.inspectPrompt(promptBox.value);
  $('privacy').textContent = result.message;
  $('privacy').classList.toggle('warning', result.hasWarning);
  searchButton.disabled =
    searchInProgress || !sourcePreferencesReady || !result.prompt || result.hasWarning;
}

function setStatus(message, state = '') {
  const status = $('status');
  $('status-message').textContent = message;
  status.dataset.state = state;
  schedulePanelStateSave();
}

function renderResultSkeletons() {
  const cards = Array.from({ length: 4 }, () => {
    const card = document.createElement('div');
    card.className = 'skeleton-card';
    card.setAttribute('aria-hidden', 'true');
    card.innerHTML = '<span class="skeleton-image"></span><span class="skeleton-line"></span><span class="skeleton-line skeleton-line--short"></span>';
    return card;
  });
  resultsContainer.replaceChildren(...cards);
}

function setLoading(loading) {
  clearTimeout(loadingNoticeTimer);
  $('loading-indicator').classList.toggle('hidden', !loading);
  searchButton.setAttribute('aria-busy', String(loading));
  if (loading) searchButton.disabled = true;
  resultsContainer.setAttribute('aria-busy', String(loading));
  resultsContainer.classList.toggle('is-refreshing', loading && displayedResults.length > 0);

  if (loading && displayedResults.length === 0) {
    renderResultSkeletons();
    loadingNoticeTimer = setTimeout(() => {
      if (searchInProgress) {
        setStatus('Still searching. Image catalogs can take a little while.');
      }
    }, 6000);
  } else if (!loading && displayedResults.length === 0) {
    resultsContainer.replaceChildren();
  }
}

function updateSourceSelectionSummary() {
  $('source-selection-summary').textContent = `${selectedSources.length} selected`;
}

function schedulePanelStateSave() {
  if (restoringPanelState) return;
  clearTimeout(panelStateSaveTimer);
  panelStateSaveTimer = setTimeout(async () => {
    const state = {
      version: 1,
      prompt: promptBox.value,
      improvement: lastImprovement,
      results: displayedResults,
      searchQueries: [...$('search-queries').querySelectorAll('li')]
        .map((item) => item.textContent),
      searchFilters: [...$('search-filters').querySelectorAll('li')]
        .map((item) => item.textContent),
      selectedIds: [...selectedIds],
      comparisonVisible: !comparison.classList.contains('hidden'),
      status: $('status').textContent,
      statusState: $('status').dataset.state || '',
    };
    try {
      await chrome.storage.session.set({ [panelStateKey]: state });
    } catch (error) {
      console.error('Could not preserve EcoLens state for this browser session.', error);
    }
  }, 120);
}

function renderPromptImprovement(improvement) {
  lastImprovement = improvement;
  const intentLabels = {
    personal_edit: 'Personal/edit',
    commonly_depicted: 'Commonly depicted',
    novel: 'Novel',
  };
  $('prompt-classification').textContent =
    `Intent: ${intentLabels[improvement.intent] || improvement.intent} · Template: ${improvement.template_label}`;
  improvedPrompt.value = improvement.improved_prompt;
  promptImprovementPanel.classList.remove('hidden');
  schedulePanelStateSave();
}

function renderResults(results) {
  displayedResults = results;
  selectedIds = new Set();
  resultsContainer.replaceChildren();
  comparison.replaceChildren();
  comparison.classList.add('hidden');
  for (const item of results) resultsContainer.append(makeCard(item));
  updateCompareButton();
  schedulePanelStateSave();
}

function renderSearchDetails(queries, filters = []) {
  const details = $('search-details');
  for (const [id, values] of [
    ['search-queries', queries],
    ['search-filters', filters],
  ]) {
    const list = $(id);
    list.replaceChildren();
    for (const value of values) {
      const item = document.createElement('li');
      item.textContent = value;
      list.append(item);
    }
  }
  details.classList.toggle('hidden', queries.length === 0 && filters.length === 0);
}

function restorePanelState(state) {
  if (!state || state.version !== 1) return;
  restoringPanelState = true;
  promptBox.value = typeof state.prompt === 'string' ? state.prompt : '';

  if (state.improvement && typeof state.improvement.improved_prompt === 'string') {
    renderPromptImprovement(state.improvement);
  }

  const validResults = Array.isArray(state.results)
    ? state.results.filter((item) => (
      item &&
      typeof item.id === 'string' &&
      typeof item.thumbnail === 'string' &&
      typeof item.sourceUrl === 'string'
    ))
    : [];
  renderSearchDetails(
    Array.isArray(state.searchQueries)
      ? state.searchQueries.filter((query) => typeof query === 'string')
      : [],
    Array.isArray(state.searchFilters)
      ? state.searchFilters.filter((filter) => typeof filter === 'string')
      : [],
  );
  renderResults(validResults);
  const resultIds = new Set(displayedResults.map((item) => item.id));
  selectedIds = new Set(
    (Array.isArray(state.selectedIds) ? state.selectedIds : [])
      .filter((id) => resultIds.has(id))
      .slice(0, 2),
  );
  resultsContainer.querySelectorAll('.select-result input').forEach((input) => {
    input.checked = selectedIds.has(input.value);
  });
  updateCompareButton();
  if (state.comparisonVisible && selectedIds.size === 2) compareSelected();

  const wasLoading = state.statusState === 'loading';
  setStatus(
    wasLoading
      ? 'The previous search was interrupted. Run it again to continue.'
      : typeof state.status === 'string'
        ? state.status
        : 'Search selected sources for openly licensed image results.',
    wasLoading ? 'warning' : typeof state.statusState === 'string' ? state.statusState : '',
  );
  restoringPanelState = false;
  updatePrivacy();
}

async function loadSourcePreferences() {
  try {
    const [stored, session] = await Promise.all([
      chrome.storage.local.get([sourcePreferenceKey, impactStatsKey]),
      chrome.storage.session.get(panelStateKey),
    ]);
    if (Array.isArray(stored[sourcePreferenceKey])) {
      const validSources = stored[sourcePreferenceKey].filter((source) => availableSources.includes(source));
      if (validSources.length) selectedSources = [...new Set(validSources)];
    }
    updateSourceSelectionSummary();
    const storedCount = stored[impactStatsKey]?.confirmedReuses;
    confirmedReuses = Number.isSafeInteger(storedCount) && storedCount > 0 ? storedCount : 0;
    sourceInputs.forEach((input) => {
      input.checked = selectedSources.includes(input.value);
    });
    updateImpactSummary();
    sourcePreferencesReady = true;
    restorePanelState(session[panelStateKey]);
    updatePrivacy();
  } catch {
    setStatus('Could not load source preferences. Reload EcoLens and try again.', 'error');
  }
}

async function recordReuse(button) {
  button.disabled = true;
  const save = impactSaveQueue.catch(() => {}).then(async () => {
    const nextCount = confirmedReuses + 1;
    await chrome.storage.local.set({
      [impactStatsKey]: {
        confirmedReuses: nextCount,
        updatedAt: new Date().toISOString(),
      },
    });
    confirmedReuses = nextCount;
    updateImpactSummary();
    return nextCount;
  });
  impactSaveQueue = save;

  try {
    const count = await save;
    button.textContent = 'Reuse counted';
    button.classList.add('reuse-button--counted');
    setStatus(`Reuse recorded locally. Your total is now ${count}.`, 'success');
  } catch {
    button.disabled = false;
    setStatus('Could not save this reuse on your device, so it was not counted.', 'error');
  }
}

async function saveSourcePreferences() {
  const nextSources = sourceInputs.filter((input) => input.checked).map((input) => input.value);
  if (!nextSources.length) {
    sourceInputs.find((input) => input.value === selectedSources[0]).checked = true;
    setStatus('Choose at least one search source.');
    return;
  }

  selectedSources = nextSources;
  updateSourceSelectionSummary();
  updatePrivacy();
  try {
    await chrome.storage.local.set({ [sourcePreferenceKey]: selectedSources });
  } catch {
    setStatus('Could not save source preferences. Your choice may not persist.', 'error');
  }
}

function makeCard(item) {
  const card = document.createElement('article');
  card.className = 'card';

  const previewTrigger = document.createElement('button');
  previewTrigger.type = 'button';
  previewTrigger.className = 'preview-trigger';
  previewTrigger.setAttribute('aria-label', `Preview full image: ${item.title}`);
  const image = document.createElement('img');
  image.loading = 'lazy';
  image.src = item.thumbnail;
  image.alt = item.title;
  previewTrigger.append(image);
  const previewLabel = document.createElement('span');
  previewLabel.textContent = 'Preview';
  previewTrigger.append(previewLabel);
  previewTrigger.addEventListener('click', () => openImagePreview(item));
  card.append(previewTrigger);

  const details = document.createElement('div');
  details.className = 'meta';

  const title = document.createElement('h2');
  title.textContent = item.title;
  details.append(title);

  const sourceLabel = document.createElement('p');
  sourceLabel.className = 'source-label';
  sourceLabel.textContent = item.source;
  details.append(sourceLabel);

  const license = document.createElement('a');
  license.className = 'license-link';
  license.textContent = `${EcoLensCore.licenseLabel(item)} — view terms`;
  if (item.licenseUrl) {
    license.href = item.licenseUrl;
    license.target = '_blank';
    license.rel = 'noopener noreferrer';
    details.append(license);
  } else {
    const missingLicenseUrl = document.createElement('p');
    missingLicenseUrl.className = 'license-missing';
    missingLicenseUrl.textContent = `${license.textContent}. License link not supplied; review the source before reuse.`;
    details.append(missingLicenseUrl);
  }

  const moreDetails = document.createElement('details');
  moreDetails.className = 'card-details';
  const moreSummary = document.createElement('summary');
  moreSummary.textContent = 'More details';
  moreDetails.append(moreSummary);
  const creator = document.createElement('p');
  creator.className = 'creator';
  creator.textContent = `Creator: ${item.creator}`;
  moreDetails.append(creator);
  const source = document.createElement('a');
  source.className = 'source-link';
  source.href = item.sourceUrl;
  source.target = '_blank';
  source.rel = 'noopener noreferrer';
  source.textContent = 'Open original source';
  moreDetails.append(source);

  const copy = document.createElement('button');
  copy.type = 'button';
  copy.className = 'copy';
  copy.textContent = 'Copy attribution';
  copy.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(EcoLensCore.attributionText(item));
      setStatus('Attribution copied. Check whether your use requires it.');
    } catch {
      setStatus('Could not access the clipboard. Open the source for attribution details.', 'error');
    }
  });
  moreDetails.append(copy);
  details.append(moreDetails);

  const actions = document.createElement('div');
  actions.className = 'card-actions';
  const reuse = document.createElement('button');
  reuse.type = 'button';
  reuse.className = 'reuse-button';
  reuse.textContent = 'Reuse instead';
  reuse.setAttribute('aria-label', `Count ${item.title} as reused instead of generating`);
  reuse.addEventListener('click', () => recordReuse(reuse));
  actions.append(reuse);

  const selectLabel = document.createElement('label');
  selectLabel.className = 'select-result';
  const select = document.createElement('input');
  select.type = 'checkbox';
  select.value = item.id;
  select.checked = selectedIds.has(item.id);
  select.addEventListener('change', () => {
    if (select.checked && selectedIds.size >= 2) {
      select.checked = false;
      setStatus('Choose up to two images to compare.');
      return;
    }
    if (select.checked) selectedIds.add(item.id);
    else selectedIds.delete(item.id);
    updateCompareButton();
    schedulePanelStateSave();
  });
  selectLabel.append(select, document.createTextNode('Compare'));
  actions.append(selectLabel);
  details.append(actions);

  card.append(details);
  return card;
}

function openImagePreview(item) {
  const dialog = $('image-preview');
  const image = $('preview-image');
  const imageMessage = $('preview-image-message');
  let usingThumbnail = !item.imageUrl || item.imageUrl === item.thumbnail;

  $('preview-title').textContent = item.title;
  $('preview-source').textContent = item.source;
  $('preview-license').textContent = `License: ${EcoLensCore.licenseLabel(item)}`;
  $('preview-creator').textContent = `Creator: ${item.creator}`;
  $('preview-source-link').href = item.sourceUrl;
  const licenseLink = $('preview-license-link');
  licenseLink.hidden = !item.licenseUrl;
  if (item.licenseUrl) licenseLink.href = item.licenseUrl;
  else licenseLink.removeAttribute('href');
  image.alt = item.title;
  image.hidden = false;
  imageMessage.classList.add('hidden');
  imageMessage.textContent = '';
  image.onerror = () => {
    if (!usingThumbnail) {
      usingThumbnail = true;
      image.src = item.thumbnail;
      imageMessage.textContent = 'Full-size preview unavailable; showing the catalog thumbnail.';
      imageMessage.classList.remove('hidden');
      return;
    }
    image.hidden = true;
    imageMessage.textContent = 'Preview unavailable. Open the original source to view this image.';
    imageMessage.classList.remove('hidden');
  };
  image.src = usingThumbnail ? item.thumbnail : item.imageUrl;
  dialog.showModal();
}

function updateCompareButton() {
  let button = $('compare-selected');
  if (!button) {
    button = document.createElement('button');
    button.id = 'compare-selected';
    button.type = 'button';
    button.className = 'compare-button';
    button.textContent = 'Compare selected images';
    button.addEventListener('click', compareSelected);
    resultsContainer.before(button);
  }
  button.hidden = selectedIds.size !== 2;
}

function compareSelected() {
  const chosen = displayedResults.filter((item) => selectedIds.has(item.id));
  if (chosen.length !== 2) return;
  comparison.replaceChildren();
  comparison.classList.remove('hidden');
  const heading = document.createElement('h2');
  heading.textContent = 'Compare image options';
  comparison.append(heading);

  const grid = document.createElement('div');
  grid.className = 'compare-grid';
  for (const item of chosen) {
    const option = document.createElement('article');
    option.className = 'compare-option';
    const image = document.createElement('img');
    image.src = item.imageUrl || item.thumbnail;
    image.alt = item.title;
    option.append(image);
    const title = document.createElement('h3');
    title.textContent = item.title;
    option.append(title);
    const source = document.createElement('p');
    source.textContent = `Source: ${item.source}`;
    option.append(source);
    const dimensions = document.createElement('p');
    dimensions.textContent = item.width && item.height ? `${item.width} × ${item.height}px` : 'Dimensions not provided';
    option.append(dimensions);
    const license = document.createElement('p');
    license.textContent = `License: ${EcoLensCore.licenseLabel(item)}`;
    option.append(license);
    const terms = document.createElement('a');
    if (item.licenseUrl) {
      terms.href = item.licenseUrl;
      terms.target = '_blank';
      terms.rel = 'noopener noreferrer';
      terms.textContent = 'Review license terms';
      option.append(terms);
    } else {
      const missingTerms = document.createElement('p');
      missingTerms.textContent = 'License link not supplied. Review the source before reuse.';
      option.append(missingTerms);
    }
    const attribution = document.createElement('button');
    attribution.type = 'button';
    attribution.textContent = 'Copy attribution';
    attribution.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(EcoLensCore.attributionText(item));
        setStatus('Attribution copied. Check whether your use requires it.');
      } catch {
        setStatus('Could not access the clipboard. Open the source for attribution details.', 'error');
      }
    });
    option.append(attribution);
    grid.append(option);
  }
  comparison.append(grid);
  schedulePanelStateSave();
}

async function runSearch() {
  const inspection = EcoLensCore.inspectPrompt(promptBox.value);
  if (!sourcePreferencesReady || !inspection.prompt || inspection.hasWarning) return;
  const requestId = ++promptRequestId;
  searchInProgress = true;
  setLoading(true);
  setStatus('Classifying prompt and preparing a template suggestion…', 'loading');
  try {
    const workflow = await EcoLensCore.processPromptBackend(inspection.prompt, {
      fetchImpl: fetch,
      coordinator,
      backendUrl: BACKEND_URL,
      sources: selectedSources,
      isCurrent: () => requestId === promptRequestId,
      onImprovement: (improvement) => {
        renderPromptImprovement(improvement);
        if (improvement.should_search) {
          const sourceLabels = selectedSources.map((source) => (
            {
              openverse: 'Openverse',
              wikimedia: 'Wikimedia Commons',
              clevelandart: 'Cleveland Museum of Art',
            }[source]
          ));
          setStatus(`Searching ${sourceLabels.join(' and ')}…`, 'loading');
        }
      },
    });
    if (requestId !== promptRequestId || workflow.kind === 'stale') return;

    if (workflow.kind === 'prompt-only') {
      renderSearchDetails([]);
      renderResults([]);
      setStatus(
        'Personal/edit prompt detected. Image-source search was skipped. Copy the improved prompt for your image editor.',
        'success',
      );
      return;
    }

    const outcome = workflow.search;
    if (requestId !== promptRequestId || outcome.kind === 'stale') return;
    renderSearchDetails(outcome.searchQueries || [], outcome.searchFilters || []);
    if (outcome.kind === 'error') {
      renderResults([]);
      setStatus(`Search failed: ${outcome.message}. Try again.`, 'error');
    } else if (outcome.kind === 'empty') {
      renderResults([]);
      setStatus(`No results found. Try a different description. ${outcome.warnings.join(' ')}`, 'empty');
    } else {
      renderResults(outcome.results);
      const warning = outcome.warnings.length ? ` ${outcome.warnings.join(' ')}` : '';
      setStatus(`${outcome.results.length} results. Review source and license details before reuse.${warning}`, outcome.warnings.length ? 'warning' : '');
    }
  } catch (error) {
    if (requestId !== promptRequestId) return;
    renderResults([]);
    setStatus(`Prompt improvement failed: ${error.message}. Try again.`, 'error');
  } finally {
    if (requestId === promptRequestId) {
      searchInProgress = false;
      setLoading(false);
      updatePrivacy();
    }
  }
}

promptBox.addEventListener('input', () => {
  promptRequestId += 1;
  const interruptedSearch = searchInProgress;
  searchInProgress = false;
  setLoading(false);
  lastImprovement = null;
  promptImprovementPanel.classList.add('hidden');
  renderSearchDetails([]);
  if (interruptedSearch) setStatus('Search paused because the prompt changed.');
  updatePrivacy();
  schedulePanelStateSave();
});
searchButton.addEventListener('click', runSearch);
sourceInputs.forEach((input) => input.addEventListener('change', saveSourcePreferences));
$('close-image-preview').addEventListener('click', () => $('image-preview').close());
$('image-preview').addEventListener('click', (event) => {
  if (event.target === $('image-preview')) $('image-preview').close();
});
$('copy-improved-prompt').addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText(improvedPrompt.value);
    setStatus('Improved prompt copied.');
  } catch {
    setStatus('Could not access the clipboard. Select and copy the prompt text.', 'error');
  }
});
updatePrivacy();
loadSourcePreferences();

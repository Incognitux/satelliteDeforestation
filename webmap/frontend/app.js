/**
 * ForestWatch — Main Map Application
 * India forest cover map with multi-preset eco-friendly route comparison
 */

// ============================================
// Configuration
// ============================================
const CONFIG = {
  // India bounds: [south, west, north, east] - expanded for forgiving panning
  indiaBounds: [[0.0, 60.0], [42.0, 102.0]],
  // India center
  indiaCenter: [22.0, 83.0],
  // Zoom levels
  minZoom: 4,
  maxZoom: 16,
  initialZoom: 5,
  // API base URL (relative to frontend)
  apiBase: '/api',
  // Tile server URL pattern
  tileBase: '/tiles'
};

// Strict India bounds matching backend INDIA_BOUNDS = [68.0, 6.0, 98.0, 38.0]
const INDIA_VALIDATION_BOUNDS = {
  minLon: 68.0,
  maxLon: 98.0,
  minLat: 6.0,
  maxLat: 38.0
};

const SESSION_PRESET_KEY = 'forestwatch_selected_preset';

// Colour-blind safe route palette & dash patterns (U1, U2, B3)
const ROUTE_PRESET_CONFIG = {
  fastest: {
    key: 'fastest',
    label: 'Fastest (Terrain Only)',
    shortLabel: 'Fastest',
    color: '#ff7f00',
    dashArray: '10, 6',
    layerCheckboxId: 'layer-fastest-route'
  },
  balanced: {
    key: 'balanced',
    label: 'Balanced (Recommended)',
    shortLabel: 'Balanced',
    color: '#377eb8',
    dashArray: null,
    layerCheckboxId: 'layer-balanced-route'
  },
  greenest: {
    key: 'greenest',
    label: 'Greenest (Forest Avoidance)',
    shortLabel: 'Greenest',
    color: '#4daf4a',
    dashArray: '3, 6',
    layerCheckboxId: 'layer-greenest-route'
  }
};

const PRESET_KEYS = ['fastest', 'balanced', 'greenest'];

// ============================================
// Helpers (Escaping, Formatting, Async Control)
// ============================================
function escapeHtml(value) {
  if (value === null || value === undefined) return '';
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function formatNumber(value, decimals = null) {
  if (value === null || value === undefined || value === '') return '—';
  const num = typeof value === 'number' ? value : Number(value);
  if (!Number.isFinite(num)) return '—';
  return decimals === null ? num.toLocaleString() : num.toFixed(decimals);
}

function debounce(fn, delayMs) {
  let timerId = null;
  return function(...args) {
    if (timerId !== null) clearTimeout(timerId);
    timerId = setTimeout(() => {
      timerId = null;
      fn.apply(this, args);
    }, delayMs);
  };
}

function sleepWithSignal(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('Aborted', 'AbortError'));
      return;
    }
    const timer = setTimeout(() => {
      if (signal) signal.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    function onAbort() {
      clearTimeout(timer);
      reject(new DOMException('Aborted', 'AbortError'));
    }
    if (signal) signal.addEventListener('abort', onAbort, { once: true });
  });
}

function createEl(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined && text !== null) el.textContent = String(text);
  return el;
}

function createMetricNode(label, valueText) {
  const wrap = createEl('div', 'route-metric');
  wrap.append(
    createEl('span', 'label', label),
    createEl('span', 'value', valueText)
  );
  return wrap;
}

function isLinearClearing(props) {
  if (!props) return false;
  return props.isLinear === 1 || props.isLinear === true || props.clearingType === 'linear_road_like';
}

function formatCrossedItems(value) {
  if (value === null || value === undefined || value === '') return '0 (None detected)';
  if (Array.isArray(value)) {
    if (value.length === 0) return '0 (None detected)';
    const names = value
      .map((item) => {
        if (typeof item === 'string') return item.trim();
        if (item && typeof item === 'object') return item.name || item.ECO_NAME || item.PA_NAME || item.id || '';
        return String(item);
      })
      .filter(Boolean);
    return names.length > 0 ? `${value.length} (${names.join(', ')})` : String(value.length);
  }
  if (typeof value === 'number') return formatNumber(value);
  return String(value);
}

function getInitialSelectedPreset() {
  try {
    const saved = sessionStorage.getItem(SESSION_PRESET_KEY);
    if (saved && PRESET_KEYS.includes(saved)) {
      return saved;
    }
  } catch (err) {
    // Ignore storage errors in restricted contexts
  }
  return 'balanced';
}

function persistSelectedPreset(preset) {
  try {
    sessionStorage.setItem(SESSION_PRESET_KEY, preset);
  } catch (err) {
    // Ignore storage errors in restricted contexts
  }
}

// ============================================
// State
// ============================================
const state = {
  map: null,
  layers: {
    base: null,
    forestCover: null,
    forestLoss: null,
    clearings: null,
    states: null,
    districts: null,
    routes: {
      fastest: null,
      balanced: null,
      greenest: null
    },
    forestSegments: null,
    startMarker: null,
    endMarker: null
  },
  ui: {
    leftPaneOpen: false,
    routeToolOpen: false,
    routeMode: false, // true when placing start/end points
    placingPoint: null, // 'start' or 'end'
    selectedPreset: getInitialSelectedPreset(),
    selectedState: null,
    selectedDistrict: null,
    layerToolOpen: false
  },
  data: {
    states: null,
    districts: null,
    currentTrendData: null,
    lastRouteData: null,
    lastEcoRouteCorridor: null,
    lastImpactData: null,
    lastComplianceData: null,
    lastChangeData: null,
    lastAssessmentPreset: null
  },
  controllers: {
    districts: null,
    metrics: null,
    trend: null,
    route: null,
    impact: null,
    compliance: null,
    change: null
  },
  metricsRequestId: 0,
  trendRequestId: 0,
  impactRequestId: 0,
  complianceRequestId: 0,
  changeRequestId: 0,
  searchItems: [],
  metricsJob: null
};

// ============================================
// Map Initialization
// ============================================
function initMap() {
  const map = L.map('map', {
    center: CONFIG.indiaCenter,
    zoom: CONFIG.initialZoom,
    minZoom: CONFIG.minZoom,
    maxZoom: CONFIG.maxZoom,
    maxBounds: CONFIG.indiaBounds,
    maxBoundsViscosity: 0.3,
    zoomControl: false,
    attributionControl: true
  });

  // Base layer - OSM Humanitarian (HOT) style
  const baseLayer = L.tileLayer('https://{s}.tile.openstreetmap.fr/hot/{z}/{x}/{y}.png', {
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors, Tiles by <a href="https://hot.openstreetmap.org/">Humanitarian OpenStreetMap Team</a>',
    subdomains: 'abc',
    maxZoom: 19
  }).addTo(map);

  // Forest cover layer (GEE tiles)
  const forestCoverLayer = L.tileLayer(`${CONFIG.tileBase}/forest-cover/{z}/{x}/{y}.png`, {
    attribution: 'Forest cover: Hansen GFC / GEE',
    opacity: 0.7,
    zIndex: 10
  });

  // Forest loss layer (GEE tiles)
  const forestLossLayer = L.tileLayer(`${CONFIG.tileBase}/forest-loss/{z}/{x}/{y}.png`, {
    attribution: 'Forest loss: Hansen GFC / GEE',
    opacity: 0.8,
    zIndex: 11
  });

  state.map = map;
  state.layers.base = baseLayer;
  state.layers.forestCover = forestCoverLayer;
  state.layers.forestLoss = forestLossLayer;

  // Event listeners
  map.on('click', onMapClick);
  map.on('zoomend', onZoomChange);

  // Load state boundaries
  loadStateBoundaries();

  // Initialize UI
  initUI();

  console.log('ForestWatch map initialized');
  return map;
}

// ============================================
// State Boundaries (GAUL Level 1)
// ============================================
async function loadStateBoundaries() {
  try {
    const response = await fetch(`${CONFIG.apiBase}/states`);
    if (!response.ok) throw new Error('Failed to load states');

    const geojson = await response.json();
    state.data.states = geojson;

    const statesLayer = L.geoJSON(geojson, {
      style: stateStyle,
      onEachFeature: (feature, layer) => {
        onEachStateFeature(feature, layer);
        layer._fwInfoBound = true;
        layer.on('click', (e) => {
          showLayerInfo('state', feature);
          e.originalEvent?.stopPropagation?.();
        });
      }
    }).addTo(state.map);

    state.layers.states = statesLayer;
    console.log(`Loaded ${geojson.features.length} states`);

    initSearch(geojson.features.map(f => ({
      name: f.properties.ADM1_NAME || f.properties.NAME_1,
      type: 'state',
      geometry: f.geometry
    })));
  } catch (error) {
    console.error('Error loading state boundaries:', error);
    showError('Failed to load state boundaries. Please check backend.');
  }
}

function stateStyle() {
  return {
    fillColor: '#ffffff',
    weight: 1.5,
    opacity: 0.8,
    color: '#333',
    fillOpacity: 0.1,
    dashArray: '3, 3'
  };
}

function highlightStateStyle() {
  return {
    fillColor: '#2d6a4f',
    weight: 2.5,
    opacity: 1,
    color: '#1b4d36',
    fillOpacity: 0.3
  };
}

function onEachStateFeature(feature, layer) {
  const name = feature.properties.ADM1_NAME || feature.properties.NAME_1 || 'Unknown';

  layer.on({
    mouseover: function() {
      if (state.ui.selectedState !== layer) {
        layer.setStyle({
          weight: 2.5,
          fillOpacity: 0.2
        });
      }
      if (!state.ui.routeMode) {
        layer.bindTooltip(escapeHtml(name), { sticky: true, direction: 'top' }).openTooltip();
      }
    },
    mouseout: function() {
      if (state.ui.selectedState !== layer) {
        layer.setStyle(stateStyle(feature));
      }
      layer.unbindTooltip();
    },
    click: function(e) {
      if (state.ui.routeMode) return;
      onStateClick(feature, layer, e);
    }
  });
}

function onStateClick(feature, layer) {
  if (state.ui.selectedState) {
    state.ui.selectedState.setStyle(stateStyle(state.ui.selectedState.feature));
  }

  layer.setStyle(highlightStateStyle(feature));
  state.ui.selectedState = layer;
  state.ui.selectedDistrict = null;

  showLeftPane('state', feature);
}

// ============================================
// District Boundaries (GAUL Level 2)
// ============================================
async function loadDistrictBoundaries(stateName) {
  if (state.controllers.districts) {
    state.controllers.districts.abort();
  }
  const controller = new AbortController();
  state.controllers.districts = controller;

  try {
    const response = await fetch(`${CONFIG.apiBase}/districts?state=${encodeURIComponent(stateName)}`, {
      signal: controller.signal
    });
    if (!response.ok) throw new Error('Failed to load districts');

    const geojson = await response.json();
    if (controller.signal.aborted) return;

    state.data.districts = geojson;

    if (state.layers.districts) {
      state.map.removeLayer(state.layers.districts);
    }

    const districtsLayer = L.geoJSON(geojson, {
      style: districtStyle,
      onEachFeature: (feature, layer) => {
        onEachDistrictFeature(feature, layer);
        layer._fwInfoBound = true;
        layer.on('click', (e) => {
          showLayerInfo('district', feature);
          e.originalEvent?.stopPropagation?.();
        });
      }
    }).addTo(state.map);

    state.layers.districts = districtsLayer;
    console.log(`Loaded ${geojson.features.length} districts for ${stateName}`);

    updateSearchWithDistricts(geojson.features);

    if (state.ui.layerToolOpen) {
      refreshLayerClickHandlers();
    }
  } catch (error) {
    if (error.name === 'AbortError') return;
    console.error('Error loading district boundaries:', error);
  } finally {
    if (state.controllers.districts === controller) {
      state.controllers.districts = null;
    }
  }
}

function districtStyle() {
  return {
    fillColor: '#e8f5e9',
    weight: 1,
    opacity: 0.6,
    color: '#2d6a4f',
    fillOpacity: 0.2
  };
}

function highlightDistrictStyle() {
  return {
    fillColor: '#2d6a4f',
    weight: 2,
    opacity: 1,
    color: '#1b4d36',
    fillOpacity: 0.4
  };
}

function onEachDistrictFeature(feature, layer) {
  const name = feature.properties.ADM2_NAME || feature.properties.NAME_2 || 'Unknown';

  layer.on({
    mouseover: function() {
      if (state.ui.selectedDistrict !== layer) {
        layer.setStyle({
          weight: 2,
          fillOpacity: 0.3
        });
      }
      if (!state.ui.routeMode) {
        const rawArea = feature?.properties?.forestAreaHa;
        const hasForestArea =
          rawArea !== null &&
          rawArea !== undefined &&
          rawArea !== '' &&
          Number.isFinite(Number(rawArea));
        const forestText = hasForestArea
          ? `Forest: ${formatNumber(rawArea)} ha`
          : 'Click for forest metrics';
        const tooltipHtml = `<strong>${escapeHtml(name)}</strong><br><span>${escapeHtml(forestText)}</span>`;
        layer.bindTooltip(tooltipHtml, { sticky: true, direction: 'top' }).openTooltip();
      }
    },
    mouseout: function() {
      if (state.ui.selectedDistrict !== layer) {
        layer.setStyle(districtStyle(feature));
      }
      layer.unbindTooltip();
    },
    click: function(e) {
      if (state.ui.routeMode) return;
      onDistrictClick(feature, layer, e);
    }
  });
}

function onDistrictClick(feature, layer) {
  if (state.ui.selectedDistrict) {
    state.ui.selectedDistrict.setStyle(districtStyle(state.ui.selectedDistrict.feature));
  }

  layer.setStyle(highlightDistrictStyle(feature));
  state.ui.selectedDistrict = layer;

  showLeftPane('district', feature);
}

// ============================================
// Forest Metrics & Left Pane
// ============================================
async function showLeftPane(type, feature) {
  const pane = document.getElementById('left-pane');
  const title = document.getElementById('pane-title');
  const content = document.getElementById('metrics-body') || document.getElementById('pane-content');
  const changePanel = document.getElementById('change-detection-panel');
  const changeResults = document.getElementById('change-results');
  const changeError = document.getElementById('change-error');

  if (state.controllers.metrics) state.controllers.metrics.abort();
  if (state.controllers.trend) state.controllers.trend.abort();
  if (state.controllers.change) {
    state.controllers.change.abort();
    state.controllers.change = null;
  }

  const controller = new AbortController();
  state.controllers.metrics = controller;
  const requestId = ++state.metricsRequestId;
  state.changeRequestId++;

  clearClearingsLayer();
  const detectBtn = document.getElementById('detect-clearings-btn');
  if (detectBtn) {
    detectBtn.disabled = false;
    detectBtn.textContent = 'Detect Clearings & Roads';
  }

  const name = type === 'district'
    ? (feature.properties.ADM2_NAME || feature.properties.NAME_2 || feature.properties.ADM1_NAME || 'Unknown')
    : (feature.properties.ADM1_NAME || feature.properties.NAME_1 || feature.properties.ADM2_NAME || 'Unknown');
  title.textContent = `${name} — Forest Metrics`;

  content.innerHTML = `
    <div class="placeholder">
      <div class="loading-spinner"></div>
      <p>Loading forest metrics...</p>
      <p class="loading-hint">Cached data loads instantly; new areas compute in 30-90s.</p>
    </div>`;

  if (changeError) {
    changeError.textContent = '';
    changeError.classList.add('hidden');
  }
  if (changeResults) {
    changeResults.replaceChildren();
    changeResults.classList.add('hidden');
  }
  if (changePanel) {
    changePanel.classList.remove('hidden');
  }

  pane.classList.remove('hidden');
  state.ui.leftPaneOpen = true;

  if (type === 'state') {
    loadDistrictBoundaries(name);
  }

  try {
    const regionType = type === 'state' ? 'state' : 'district';
    const stateName = type === 'district'
      ? (feature.properties.ADM1_NAME || state.ui.selectedState?.feature?.properties?.ADM1_NAME || null)
      : null;

    const requestedYearStart = 2015;
    const requestedYearEnd = 2024;
    const response = await fetch(`${CONFIG.apiBase}/metrics`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      signal: controller.signal,
      body: JSON.stringify({
        // Omit geometry: backend resolves from DB cache for named regions (avoids 500KB payload limit)
        year_start: requestedYearStart,
        year_end: requestedYearEnd,
        region_type: regionType,
        region_name: name,
        state_name: stateName
      })
    });
    if (!response.ok) throw new Error('Failed to start metrics computation');

    const jobData = await response.json();
    if (controller.signal.aborted || requestId !== state.metricsRequestId) return;

    if (jobData.fromCache) {
      renderMetrics(content, jobData, name, requestedYearStart, requestedYearEnd);
    } else {
      state.metricsJob = jobData.job_id;
      await pollMetricsJob(jobData.job_id, content, name, controller.signal, requestId, requestedYearStart, requestedYearEnd);
    }
  } catch (error) {
    if (error.name === 'AbortError' || requestId !== state.metricsRequestId) return;
    console.error('Error fetching metrics:', error);
    content.innerHTML = '<div class="placeholder" style="color: #c62828;">Failed to load metrics. Please try again.</div>';
  } finally {
    if (state.controllers.metrics === controller) {
      state.controllers.metrics = null;
    }
  }
}

async function pollMetricsJob(jobId, content, regionName, signal, requestId, requestedYearStart = 2015, requestedYearEnd = 2024) {
  const maxAttempts = 180;
  let attempts = 0;

  while (attempts < maxAttempts) {
    await sleepWithSignal(500, signal);
    if (signal?.aborted || requestId !== state.metricsRequestId) return;
    attempts++;

    try {
      const response = await fetch(`${CONFIG.apiBase}/metrics/status/${jobId}`, { signal });
      if (!response.ok) continue;

      const job = await response.json();
      if (signal?.aborted || requestId !== state.metricsRequestId) return;

      if (job.status === 'completed') {
        renderMetrics(content, job.result, regionName, requestedYearStart, requestedYearEnd);
        return;
      } else if (job.status === 'failed') {
        content.innerHTML = `<div class="placeholder" style="color: #c62828;">Failed: ${escapeHtml(job.error || 'Unknown error')}</div>`;
        return;
      }

      const progress = Math.min(90, Math.round(attempts * 100 / maxAttempts));
      content.innerHTML = `
        <div class="placeholder">
          <div class="loading-spinner"></div>
          <p>Computing forest metrics... ${progress}%</p>
          <p class="loading-hint">This may take 30-90 seconds for large areas.</p>
        </div>`;
    } catch (error) {
      if (error.name === 'AbortError') return;
      console.error('Polling error:', error);
    }
  }

  content.innerHTML = '<div class="placeholder" style="color: #c62828;">Request timed out. Please try again.</div>';
}

function renderMetrics(container, metrics, _regionName, requestedYearStart, requestedYearEnd) {
  const {
    forestAreaHa,
    forestCoverPct,
    annualLossHa,
    trendData
  } = metrics;
  const yearStart = metrics?.year_start ?? metrics?.yearStart ?? requestedYearStart ?? 2015;
  const yearEnd = metrics?.year_end ?? metrics?.yearEnd ?? requestedYearEnd ?? 2024;

  state.data.currentTrendData = trendData;

  container.innerHTML = `
    <div class="metrics-grid">
      <div class="metric-card">
        <div class="metric-label">Forest Area</div>
        <div class="metric-value">${formatNumber(forestAreaHa)}<span class="metric-unit">ha</span></div>
      </div>
      <div class="metric-card">
        <div class="metric-label">Forest Cover</div>
        <div class="metric-value">${formatNumber(forestCoverPct, 1)}<span class="metric-unit">%</span></div>
      </div>
      <div class="metric-card">
        <div class="metric-label">Annual Loss (avg)</div>
        <div class="metric-value">${formatNumber(annualLossHa)}<span class="metric-unit">ha/yr</span></div>
      </div>
      <div class="metric-card">
        <div class="metric-label">Net Change (${escapeHtml(yearStart)}–${escapeHtml(yearEnd)})</div>
        <div class="metric-value" style="color: ${(metrics.netChangeHa || 0) < 0 ? '#c62828' : '#2d6a4f'}">
          ${formatNumber(metrics.netChangeHa)}<span class="metric-unit">ha</span>
        </div>
      </div>
    </div>

    <div class="trend-controls">
      <label for="trend-period">Trend Period</label>
      <select id="trend-period">
        <option value="10" selected>10 Years (2015-2024)</option>
        <option value="5">5 Years (2019-2024)</option>
        <option value="3">3 Years (2021-2024)</option>
      </select>
    </div>

    <div class="chart-container">
      <canvas id="trend-chart"></canvas>
    </div>
  `;

  renderTrendChart(trendData);

  const periodSelect = document.getElementById('trend-period');
  if (periodSelect) {
    periodSelect.addEventListener('change', async (e) => {
      const years = parseInt(e.target.value, 10);
      const yearEnd = 2024;
      const yearStart = yearEnd - years + 1;

      if (state.controllers.trend) state.controllers.trend.abort();
      const trendController = new AbortController();
      state.controllers.trend = trendController;
      const trendReqId = ++state.trendRequestId;

      try {
        const isDistrict = !!state.ui.selectedDistrict;
        const name = isDistrict
          ? (state.ui.selectedDistrict?.feature?.properties?.ADM2_NAME || state.ui.selectedDistrict?.feature?.properties?.NAME_2)
          : state.ui.selectedState?.feature?.properties?.ADM1_NAME;
        const regionType = isDistrict ? 'district' : 'state';
        const stateName = isDistrict ? state.ui.selectedState?.feature?.properties?.ADM1_NAME : null;

        const canvas = document.getElementById('trend-chart');
        if (canvas) {
          const context = canvas.getContext('2d');
          context.fillStyle = '#999';
          context.font = '14px sans-serif';
          context.textAlign = 'center';
          context.fillText(
            'Loading...',
            canvas.width / 2 / (window.devicePixelRatio || 1),
            canvas.height / 2 / (window.devicePixelRatio || 1)
          );
        }

        const response = await fetch(`${CONFIG.apiBase}/metrics`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          signal: trendController.signal,
          body: JSON.stringify({
            // Omit geometry: backend resolves from DB cache for named regions (avoids 500KB payload limit)
            year_start: yearStart,
            year_end: yearEnd,
            region_type: regionType,
            region_name: name,
            state_name: stateName
          })
        });
        if (!response.ok) throw new Error('Failed to start metrics computation');

        const jobData = await response.json();
        if (trendController.signal.aborted || trendReqId !== state.trendRequestId) return;

        if (jobData.fromCache) {
          state.data.currentTrendData = jobData.trendData;
          renderTrendChart(jobData.trendData);
        } else {
          const result = await pollMetricsJobSimple(jobData.job_id, trendController.signal, trendReqId);
          if (result && trendReqId === state.trendRequestId) {
            state.data.currentTrendData = result.trendData;
            renderTrendChart(result.trendData);
          }
        }
      } catch (error) {
        if (error.name === 'AbortError') return;
        console.error('Error updating trend:', error);
      } finally {
        if (state.controllers.trend === trendController) {
          state.controllers.trend = null;
        }
      }
    });
  }
}

async function pollMetricsJobSimple(jobId, signal, requestId) {
  const maxAttempts = 180;
  let attempts = 0;

  while (attempts < maxAttempts) {
    await sleepWithSignal(500, signal);
    if (signal?.aborted || requestId !== state.trendRequestId) return null;
    attempts++;

    try {
      const response = await fetch(`${CONFIG.apiBase}/metrics/status/${jobId}`, { signal });
      if (!response.ok) continue;

      const job = await response.json();
      if (job.status === 'completed') {
        return job.result;
      } else if (job.status === 'failed') {
        console.error('Metrics job failed:', job.error);
        return null;
      }
    } catch (error) {
      if (error.name === 'AbortError') return null;
      console.error('Polling error:', error);
    }
  }
  return null;
}

function renderTrendChart(trendData) {
  const ctx = document.getElementById('trend-chart');
  if (!ctx) return;

  if (window.trendChartInstance) {
    window.trendChartInstance.destroy();
  }

  const canvas = ctx;
  const context = canvas.getContext('2d');
  const dpr = window.devicePixelRatio || 1;
  const width = canvas.parentElement.clientWidth || 300;
  const height = 240;
  canvas.width = width * dpr;
  canvas.height = height * dpr;
  context.setTransform(dpr, 0, 0, dpr, 0, 0);
  canvas.style.width = `${width}px`;
  canvas.style.height = `${height}px`;

  if (!trendData || trendData.length === 0) {
    context.fillStyle = '#999';
    context.font = '14px sans-serif';
    context.textAlign = 'center';
    context.fillText('No trend data available', width / 2, height / 2);
    return;
  }

  const years = trendData.map(d => d.year);
  const values = trendData.map(d => d.forestAreaHa);

  const minVal = Math.min(...values);
  const maxVal = Math.max(...values);
  const range = maxVal - minVal || 1;

  const padding = { top: 20, right: 12, bottom: 38, left: 60 };
  const chartWidth = width - padding.left - padding.right;
  const chartHeight = height - padding.top - padding.bottom;

  context.strokeStyle = '#ddd';
  context.lineWidth = 1;

  context.beginPath();
  context.moveTo(padding.left, padding.top);
  context.lineTo(padding.left, padding.top + chartHeight);
  context.lineTo(padding.left + chartWidth, padding.top + chartHeight);
  context.stroke();

  context.fillStyle = '#666';
  context.font = '11px sans-serif';
  context.textAlign = 'right';
  context.textBaseline = 'middle';
  for (let i = 0; i <= 4; i++) {
    const val = minVal + (range * i / 4);
    const y = padding.top + chartHeight - (chartHeight * i / 4);
    context.fillText(`${(val / 1000).toFixed(0)}k`, padding.left - 8, y);
  }

  context.textAlign = 'center';
  context.textBaseline = 'top';
  years.forEach((year, i) => {
    const x = padding.left + (chartWidth * i / (years.length - 1 || 1));
    context.fillText(year.toString(), x, padding.top + chartHeight + 6);
  });

  context.strokeStyle = '#2d6a4f';
  context.lineWidth = 2;
  context.lineCap = 'round';
  context.lineJoin = 'round';

  context.beginPath();
  values.forEach((val, i) => {
    const x = padding.left + (chartWidth * i / (values.length - 1 || 1));
    const y = padding.top + chartHeight - (chartHeight * (val - minVal) / range);
    if (i === 0) context.moveTo(x, y);
    else context.lineTo(x, y);
  });
  context.stroke();

  context.fillStyle = '#2d6a4f';
  values.forEach((val, i) => {
    const x = padding.left + (chartWidth * i / (values.length - 1 || 1));
    const y = padding.top + chartHeight - (chartHeight * (val - minVal) / range);
    context.beginPath();
    context.arc(x, y, 4, 0, Math.PI * 2);
    context.fill();
  });

  context.save();
  context.translate(15, height / 2);
  context.rotate(-Math.PI / 2);
  context.fillStyle = '#666';
  context.font = '11px sans-serif';
  context.textAlign = 'center';
  context.fillText('Forest Area (ha)', 0, 0);
  context.restore();

  window.trendChartInstance = { destroy: () => {} };
}

// ============================================
// Search Functionality
// ============================================
function initSearch(stateItems) {
  const input = document.getElementById('search-input');
  const results = document.getElementById('search-results');

  state.searchItems = stateItems;

  const stateIcon = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2v20M12 2l-6 6h12l-6 6"/></svg>`;
  const districtIcon = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/></svg>`;

  input.addEventListener('input', (e) => {
    const query = e.target.value.toLowerCase().trim();
    if (query.length < 1) {
      results.classList.add('hidden');
      return;
    }

    const matches = state.searchItems.filter(item =>
      item.name && item.name.toLowerCase().includes(query)
    ).slice(0, 10);

    if (matches.length === 0) {
      results.classList.add('hidden');
      return;
    }

    results.innerHTML = matches.map(item => {
      const icon = item.type === 'state' ? stateIcon : districtIcon;
      return `
        <div class="search-result-item" data-type="${escapeHtml(item.type)}" data-name="${escapeHtml(item.name)}">
          <span class="result-icon">${icon}</span>
          <div class="result-info">
            <div class="result-name">${escapeHtml(item.name)}</div>
            <div class="result-type">${escapeHtml(item.type)}</div>
          </div>
        </div>
      `;
    }).join('');

    results.classList.remove('hidden');

    results.querySelectorAll('.search-result-item').forEach(el => {
      el.addEventListener('click', () => {
        selectSearchResult(el.dataset.name, el.dataset.type);
      });
    });
  });

  document.addEventListener('click', (e) => {
    if (!e.target.closest('.search-container')) {
      results.classList.add('hidden');
    }
  });
}

function updateSearchWithDistricts(districtFeatures) {
  const districtItems = districtFeatures.map(f => ({
    name: f.properties.ADM2_NAME || f.properties.NAME_2,
    type: 'district',
    geometry: f.geometry
  }));
  state.searchItems = [...state.searchItems.filter(i => i.type === 'state'), ...districtItems];
}

function selectSearchResult(name, type) {
  const results = document.getElementById('search-results');
  const input = document.getElementById('search-input');

  results.classList.add('hidden');
  input.value = '';

  if (type === 'state' && state.layers.states) {
    state.layers.states.eachLayer(layer => {
      const layerName = layer.feature.properties.ADM1_NAME || layer.feature.properties.NAME_1;
      if (layerName === name) {
        onStateClick(layer.feature, layer);
      }
    });
  } else if (type === 'district' && state.layers.districts) {
    state.layers.districts.eachLayer(layer => {
      const layerName = layer.feature.properties.ADM2_NAME || layer.feature.properties.NAME_2;
      if (layerName === name) {
        onDistrictClick(layer.feature, layer);
      }
    });
  }
}

// ============================================
// Route Tool (Multi-Preset Comparison & Trade-off)
// ============================================
function initRouteTool() {
  const toggleBtn = document.getElementById('toggle-route');
  const routeTool = document.getElementById('route-tool');
  const closeBtn = document.getElementById('close-route');
  const routeForm = document.getElementById('route-form');
  const startInput = document.getElementById('start-point');
  const endInput = document.getElementById('end-point');
  const clearBtn = document.getElementById('clear-route');
  const assessBtn = document.getElementById('assess-impact-compliance-btn');
  const corridorChangeBtn = document.getElementById('detect-corridor-clearings-btn');
  const bufferWidthSelect = document.getElementById('buffer-width-select');
  const boundaryInput = document.getElementById('approved-boundary-input');
  const boundaryFileInput = document.getElementById('approved-boundary-file');

  toggleBtn.addEventListener('click', () => {
    state.ui.routeToolOpen = !state.ui.routeToolOpen;
    routeTool.classList.toggle('hidden', !state.ui.routeToolOpen);
    toggleBtn.setAttribute('aria-expanded', String(state.ui.routeToolOpen));

    if (state.ui.routeToolOpen && state.ui.layerToolOpen) {
      state.ui.layerToolOpen = false;
      document.getElementById('layer-tool').classList.add('hidden');
      document.getElementById('toggle-layers').setAttribute('aria-expanded', 'false');
    }
  });

  closeBtn.addEventListener('click', () => {
    abortRouteAnalysisControllers();
    state.ui.routeToolOpen = false;
    routeTool.classList.add('hidden');
    toggleBtn.setAttribute('aria-expanded', 'false');
  });

  startInput.addEventListener('click', () => enterRouteMode('start'));
  endInput.addEventListener('click', () => enterRouteMode('end'));

  if (routeForm) {
    routeForm.addEventListener('submit', generateRoute);
  }
  clearBtn.addEventListener('click', clearRoute);

  initPresetControl();

  if (assessBtn) {
    assessBtn.addEventListener('click', runImpactAndCompliance);
  }
  if (corridorChangeBtn) {
    corridorChangeBtn.addEventListener('click', runCorridorChangeDetection);
  }
  if (bufferWidthSelect) {
    bufferWidthSelect.addEventListener('change', () => {
      const selectedRoute = getSelectedPresetRoute();
      if (selectedRoute?.geometry) {
        state.data.lastEcoRouteCorridor = buildRouteAoiGeometry(
          selectedRoute,
          null,
          null,
          getSelectedBufferWidthM()
        );
      }
      abortAnalysisControllers();
      clearAssessmentOutputs();
    });
  }
  if (boundaryInput) {
    boundaryInput.addEventListener('input', () => {
      const errEl = document.getElementById('boundary-error');
      if (errEl) {
        errEl.textContent = '';
        errEl.classList.add('hidden');
      }
      const filenameEl = document.getElementById('approved-boundary-filename');
      if (filenameEl && !boundaryInput.value.trim()) {
        filenameEl.textContent = 'Buffer fallback if empty';
      }
    });
  }
  if (boundaryFileInput) {
    boundaryFileInput.addEventListener('change', async (e) => {
      const file = e.target.files && e.target.files[0];
      const errEl = document.getElementById('boundary-error');
      const filenameEl = document.getElementById('approved-boundary-filename');
      if (!file) return;

      const showUploadError = (message) => {
        if (errEl) {
          errEl.textContent = message;
          errEl.classList.remove('hidden');
        }
        e.target.value = '';
        if (filenameEl && (!boundaryInput || !boundaryInput.value.trim())) {
          filenameEl.textContent = 'Buffer fallback if empty';
        }
      };

      const maxBytes = 500 * 1024;
      if (file.size > maxBytes) {
        showUploadError('Boundary file exceeds the 500 KB maximum size limit.');
        return;
      }

      const fileNameLower = String(file.name || '').toLowerCase();
      const hasValidExt = fileNameLower.endsWith('.json') || fileNameLower.endsWith('.geojson');
      const fileTypeLower = String(file.type || '').toLowerCase();
      const hasValidMime =
        fileTypeLower === 'application/json' ||
        fileTypeLower === 'application/geo+json' ||
        fileTypeLower === 'text/json';

      if (!hasValidExt && !hasValidMime) {
        showUploadError('Unsupported file type. Upload a .json or .geojson file.');
        return;
      }

      try {
        const text = await file.text();
        if (!text.trim()) {
          showUploadError('Uploaded boundary file is empty.');
          return;
        }
        const parsedCheck = parseOptionalApprovedBoundary(text);
        if (!parsedCheck.valid) {
          showUploadError(parsedCheck.error);
          return;
        }
        if (boundaryInput) boundaryInput.value = text;
        if (filenameEl) filenameEl.textContent = file.name;
        if (errEl) {
          errEl.textContent = '';
          errEl.classList.add('hidden');
        }
      } catch (err) {
        showUploadError('Failed to read boundary file.');
      }
    });
  }
}

function initPresetControl() {
  const container = document.getElementById('preset-segmented-control');
  if (!container) return;

  const buttons = Array.from(container.querySelectorAll('.segment-btn'));
  buttons.forEach((btn, idx) => {
    btn.addEventListener('click', () => {
      const preset = btn.dataset.preset;
      if (preset) selectRoutePreset(preset);
    });
    btn.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
        e.preventDefault();
        const nextIdx = e.key === 'ArrowRight'
          ? (idx + 1) % buttons.length
          : (idx - 1 + buttons.length) % buttons.length;
        buttons[nextIdx].focus();
        const preset = buttons[nextIdx].dataset.preset;
        if (preset) selectRoutePreset(preset);
      }
    });
  });

  syncSegmentedPresetUI(state.ui.selectedPreset);
}

function syncSegmentedPresetUI(presetKey) {
  const container = document.getElementById('preset-segmented-control');
  if (!container) return;
  container.querySelectorAll('.segment-btn').forEach((btn) => {
    const isActive = btn.dataset.preset === presetKey;
    btn.classList.toggle('active', isActive);
    btn.setAttribute('aria-checked', String(isActive));
  });
}

function abortAnalysisControllers() {
  if (state.controllers.impact) {
    state.controllers.impact.abort();
    state.controllers.impact = null;
  }
  if (state.controllers.compliance) {
    state.controllers.compliance.abort();
    state.controllers.compliance = null;
  }
  if (state.controllers.change) {
    state.controllers.change.abort();
    state.controllers.change = null;
  }
  state.impactRequestId++;
  state.complianceRequestId++;
  state.changeRequestId++;

  const assessBtn = document.getElementById('assess-impact-compliance-btn');
  if (assessBtn) {
    assessBtn.disabled = false;
    assessBtn.textContent = 'Assess Impact & Compliance';
  }
  const corridorChangeBtn = document.getElementById('detect-corridor-clearings-btn');
  if (corridorChangeBtn) {
    corridorChangeBtn.disabled = false;
    corridorChangeBtn.textContent = 'Detect Clearings & Roads (2019–2024)';
  }
}

function abortRouteAnalysisControllers() {
  if (state.controllers.route) {
    state.controllers.route.abort();
    state.controllers.route = null;
  }
  abortAnalysisControllers();
}

function enterRouteMode(pointType) {
  state.ui.routeMode = true;
  state.ui.placingPoint = pointType;

  const startInput = document.getElementById('start-point');
  const endInput = document.getElementById('end-point');

  startInput.style.background = pointType === 'start' ? '#e8f5e9' : '';
  endInput.style.background = pointType === 'end' ? '#e8f5e9' : '';

  state.map.getContainer().style.cursor = 'crosshair';
}

function exitRouteMode() {
  state.ui.routeMode = false;
  state.ui.placingPoint = null;

  const startInput = document.getElementById('start-point');
  const endInput = document.getElementById('end-point');

  startInput.style.background = '';
  endInput.style.background = '';

  state.map.getContainer().style.cursor = '';
}

function onMapClick(e) {
  if (!state.ui.routeMode) return;

  const { lat, lng } = e.latlng;
  const coordStr = `${lat.toFixed(5)}, ${lng.toFixed(5)}`;

  if (state.ui.placingPoint === 'start') {
    setStartPoint(lat, lng, coordStr);
  } else if (state.ui.placingPoint === 'end') {
    setEndPoint(lat, lng, coordStr);
  }

  clearRouteError();
  exitRouteMode();
  updateGenerateButton();
}

function setStartPoint(lat, lng, coordStr) {
  const input = document.getElementById('start-point');
  input.value = coordStr;
  input.dataset.lat = lat;
  input.dataset.lng = lng;

  if (state.layers.startMarker) {
    state.map.removeLayer(state.layers.startMarker);
  }
  state.layers.startMarker = L.marker([lat, lng], {
    icon: L.divIcon({
      className: 'route-marker start',
      html: '<div class="marker-dot"></div>',
      iconSize: [24, 24],
      iconAnchor: [12, 12]
    })
  }).addTo(state.map);
}

function setEndPoint(lat, lng, coordStr) {
  const input = document.getElementById('end-point');
  input.value = coordStr;
  input.dataset.lat = lat;
  input.dataset.lng = lng;

  if (state.layers.endMarker) {
    state.map.removeLayer(state.layers.endMarker);
  }
  state.layers.endMarker = L.marker([lat, lng], {
    icon: L.divIcon({
      className: 'route-marker end',
      html: '<div class="marker-dot"></div>',
      iconSize: [24, 24],
      iconAnchor: [12, 12]
    })
  }).addTo(state.map);
}

function updateGenerateButton() {
  const generateBtn = document.getElementById('generate-route');
  const clearBtn = document.getElementById('clear-route');
  const hasStart = Boolean(document.getElementById('start-point')?.dataset.lat);
  const hasEnd = Boolean(document.getElementById('end-point')?.dataset.lat);

  if (generateBtn) generateBtn.disabled = !(hasStart && hasEnd);
  if (clearBtn) clearBtn.disabled = !(hasStart || hasEnd);
}

function showRouteError(message) {
  const errEl = document.getElementById('route-error');
  if (!errEl) return;
  errEl.textContent = message;
  errEl.classList.remove('hidden');
}

function clearRouteError() {
  const errEl = document.getElementById('route-error');
  if (!errEl) return;
  errEl.textContent = '';
  errEl.classList.add('hidden');
}

function setRouteFormLoading(isLoading) {
  const form = document.getElementById('route-form');
  const generateBtn = document.getElementById('generate-route');
  if (!form || !generateBtn) return;

  const controls = form.querySelectorAll('input, select, button');
  controls.forEach((ctrl) => {
    ctrl.disabled = isLoading;
  });

  if (isLoading) {
    generateBtn.innerHTML = '<span class="btn-spinner" aria-hidden="true"></span><span>Generating Routes...</span>';
  } else {
    generateBtn.textContent = 'Generate Routes';
    updateGenerateButton();
  }
}

function isWithinIndiaBounds(lng, lat) {
  return (
    lng >= INDIA_VALIDATION_BOUNDS.minLon &&
    lng <= INDIA_VALIDATION_BOUNDS.maxLon &&
    lat >= INDIA_VALIDATION_BOUNDS.minLat &&
    lat <= INDIA_VALIDATION_BOUNDS.maxLat
  );
}

function normalizeGeeRouteToCompare(rawData, infraType) {
  const direct = rawData.directRoute || {};
  const eco = rawData.ecoRoute || direct;
  const alts = Array.isArray(rawData.alternativeRoutes) ? rawData.alternativeRoutes : [];
  const green = alts[0] || eco;

  const fastDist = Number(direct.distanceKm) || 0;
  const fastForest = Number(direct.forestCrossedHa) || 0;

  function toPresetEntry(src, presetKey) {
    const dKm = Number(src.distanceKm) || 0;
    const fHa = Number(src.forestCrossedHa) || 0;
    const extraKm = dKm - fastDist;
    const extraPct = fastDist > 0 ? (extraKm / fastDist) * 100 : 0;
    const savedHa = fastForest - fHa;
    const redPct = fastForest > 0 ? (savedHa / fastForest) * 100 : 0;
    return {
      preset: presetKey,
      label: ROUTE_PRESET_CONFIG[presetKey].label,
      geometry: src.geometry,
      distanceKm: Number(dKm.toFixed(2)),
      forestCrossedHa: Number(fHa.toFixed(2)),
      protectedCrossedHa: 0,
      waterCrossings: 0,
      meanSlopeDeg: 0,
      slopePenalty: 0,
      impactScore: Number(src.impactScore) || 0,
      impactComponents: src.impactComponents || {
        forestHa: Number(fHa.toFixed(2)),
        protectedHa: 0,
        waterCrossings: 0,
        meanSlopeDeg: 0,
        slopePenalty: 0,
        distanceKm: Number(dKm.toFixed(2)),
        weights: { forest: 1.0, protected: 2.0, waterCrossing: 5.0, slope: 1.0 },
        formula: '(forestHa + 2*protectedHa + 5*waterCrossings + slopePenalty) / distanceKm'
      },
      forestSegments: src.forestSegments || { type: 'FeatureCollection', features: [] },
      extraKmVsFastest: Number(extraKm.toFixed(2)),
      extraPctVsFastest: Number(extraPct.toFixed(1)),
      forestSavedHaVsFastest: Number(savedHa.toFixed(2)),
      forestReductionPctVsFastest: Number(redPct.toFixed(1))
    };
  }

  const fastest = toPresetEntry(direct, 'fastest');
  const balanced = toPresetEntry(eco, 'balanced');
  const greenest = toPresetEntry(green, 'greenest');

  return {
    fastest,
    balanced,
    greenest,
    comparison: {
      fastest,
      balanced,
      greenest,
      savings: {
        balancedVsFastest: {
          extraKm: balanced.extraKmVsFastest,
          extraPct: balanced.extraPctVsFastest,
          forestSavedHa: balanced.forestSavedHaVsFastest,
          forestReductionPct: balanced.forestReductionPctVsFastest
        },
        greenestVsFastest: {
          extraKm: greenest.extraKmVsFastest,
          extraPct: greenest.extraPctVsFastest,
          forestSavedHa: greenest.forestSavedHaVsFastest,
          forestReductionPct: greenest.forestReductionPctVsFastest
        }
      }
    },
    kneeWeight: 2.5,
    tradeoffSweep: [],
    infrastructureType: infraType,
    method: rawData.method || 'gee_detour_fallback'
  };
}

async function generateRoute(e) {
  if (e && typeof e.preventDefault === 'function') {
    e.preventDefault();
  }

  const startInput = document.getElementById('start-point');
  const endInput = document.getElementById('end-point');
  const infraSelect = document.getElementById('infrastructure-type');
  const modeSelect = document.getElementById('routing-mode');
  const bufferInput = document.getElementById('routing-buffer');
  const resolutionSelect = document.getElementById('routing-resolution');
  const resultsDiv = document.getElementById('route-results');

  const startLat = parseFloat(startInput.dataset.lat);
  const startLng = parseFloat(startInput.dataset.lng);
  const endLat = parseFloat(endInput.dataset.lat);
  const endLng = parseFloat(endInput.dataset.lng);

  clearRouteError();

  if (!Number.isFinite(startLat) || !Number.isFinite(startLng) ||
      !Number.isFinite(endLat) || !Number.isFinite(endLng)) {
    showRouteError('Select both start and destination points on the map.');
    return;
  }

  if (!isWithinIndiaBounds(startLng, startLat) || !isWithinIndiaBounds(endLng, endLat)) {
    showRouteError('Point outside India bounds (expected 6°–38°N, 68°–98°E).');
    return;
  }

  if (Math.abs(startLng - endLng) < 1e-7 && Math.abs(startLat - endLat) < 1e-7) {
    showRouteError('Start and destination must be different points.');
    return;
  }

  const routingMode = modeSelect?.value || 'local';
  const rawBuffer = parseFloat(bufferInput?.value);
  const bufferKm = Number.isFinite(rawBuffer) ? Math.min(50, Math.max(1, rawBuffer)) : 20;
  const routingScale = parseInt(resolutionSelect?.value, 10) || 100;

  abortRouteAnalysisControllers();
  resetAssessmentPanels();
  state.data.lastRouteData = null;
  state.data.lastEcoRouteCorridor = null;

  const controller = new AbortController();
  state.controllers.route = controller;

  setRouteFormLoading(true);
  resultsDiv.classList.add('hidden');

  try {
    let data;

    if (routingMode === 'gee_detour') {
      const response = await fetch(`${CONFIG.apiBase}/route`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        body: JSON.stringify({
          start: [startLng, startLat],
          end: [endLng, endLat],
          infrastructure_type: infraSelect.value,
          use_local_routing: false
        })
      });

      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(error.detail || 'Failed to generate routes');
      }

      const rawData = await response.json();
      if (controller.signal.aborted) return;
      data = normalizeGeeRouteToCompare(rawData, infraSelect.value);
    } else {
      const response = await fetch(`${CONFIG.apiBase}/route/compare`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        body: JSON.stringify({
          start: [startLng, startLat],
          end: [endLng, endLat],
          infrastructure_type: infraSelect.value,
          buffer_km: bufferKm,
          routing_scale: routingScale,
          auto_knee: true,
          include_alternatives: false
        })
      });

      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(error.detail || 'Failed to generate route comparison');
      }

      data = await response.json();
      if (controller.signal.aborted) return;
    }

    state.data.lastRouteData = data;

    // Render all 3 routes + forest-crossing segments (W4, U1, U2, U7)
    renderComparisonRoutes(data);
    renderForestSegments(data);
    fitAllRouteBounds();

    // Render comparison panel + trade-off chart (P1-P4, T2, T4)
    showRouteComparison(data);

    // Sync selection highlight & corridor for C2-C3 (U4, U6)
    selectRoutePreset(state.ui.selectedPreset);

    // Reveal C1-C3 Impact & Compliance review controls
    const assessmentPanel = document.getElementById('route-assessment-panel');
    if (assessmentPanel && getSelectedPresetRoute()?.geometry) {
      assessmentPanel.classList.remove('hidden');
    }
  } catch (error) {
    if (error.name === 'AbortError') return;
    console.error('Route generation error:', error);
    showRouteError(error.message || 'Failed to generate routes. Please try again.');
  } finally {
    if (state.controllers.route === controller) {
      state.controllers.route = null;
    }
    setRouteFormLoading(false);
  }
}

function getSelectedPresetRoute(data = state.data.lastRouteData) {
  if (!data) return null;
  const preset = state.ui.selectedPreset;
  return data[preset] || data.balanced || data.fastest || data.greenest || null;
}

function getRouteStyle(presetKey, selectedPreset) {
  const cfg = ROUTE_PRESET_CONFIG[presetKey];
  const isSelected = presetKey === selectedPreset;
  return {
    color: cfg.color,
    weight: isSelected ? 5 : 2,
    opacity: isSelected ? 0.95 : 0.45,
    dashArray: cfg.dashArray,
    lineCap: 'round',
    lineJoin: 'round'
  };
}

function buildRouteTooltipHtml(presetKey, routeObj) {
  const cfg = ROUTE_PRESET_CONFIG[presetKey];
  const deltaText = presetKey === 'fastest'
    ? 'Baseline (Fastest)'
    : `+${formatNumber(routeObj.extraKmVsFastest, 1)} km vs Fastest`;

  return `
    <div class="route-tooltip-inner">
      <strong>${escapeHtml(cfg.label)}</strong><br>
      Distance: ${formatNumber(routeObj.distanceKm, 1)} km<br>
      Forest Crossed: ${formatNumber(routeObj.forestCrossedHa, 1)} ha<br>
      ${escapeHtml(deltaText)}
    </div>
  `;
}

function renderComparisonRoutes(data) {
  PRESET_KEYS.forEach((presetKey) => {
    if (state.layers.routes[presetKey]) {
      state.map.removeLayer(state.layers.routes[presetKey]);
      state.layers.routes[presetKey] = null;
    }

    const routeObj = data?.[presetKey];
    if (!routeObj || !routeObj.geometry) return;

    const cfg = ROUTE_PRESET_CONFIG[presetKey];
    const routeLayer = L.geoJSON(routeObj.geometry, {
      style: () => getRouteStyle(presetKey, state.ui.selectedPreset),
      onEachFeature: (feature, layer) => {
        feature.properties = {
          ...(feature.properties || {}),
          preset: presetKey,
          label: cfg.label,
          distanceKm: routeObj.distanceKm,
          forestCrossedHa: routeObj.forestCrossedHa,
          extraKmVsFastest: routeObj.extraKmVsFastest
        };
        layer._fwInfoBound = true;
        layer.bindTooltip(buildRouteTooltipHtml(presetKey, routeObj), {
          sticky: true,
          direction: 'top'
        });
        layer.on('click', (e) => {
          selectRoutePreset(presetKey);
          showLayerInfo('route', feature);
          e.originalEvent?.stopPropagation?.();
        });
      }
    }).addTo(state.map);

    state.layers.routes[presetKey] = routeLayer;

    const checkbox = document.getElementById(cfg.layerCheckboxId);
    if (checkbox) checkbox.checked = true;
  });

  const routeLayersGroup = document.getElementById('route-layers-group');
  if (routeLayersGroup) {
    routeLayersGroup.hidden = false;
    routeLayersGroup.style.display = 'block';
  }
}

function renderForestSegments(data) {
  if (state.layers.forestSegments) {
    state.map.removeLayer(state.layers.forestSegments);
    state.layers.forestSegments = null;
  }

  const allFeatures = [];
  PRESET_KEYS.forEach((presetKey) => {
    const routeObj = data?.[presetKey];
    const features = routeObj?.forestSegments?.features;
    if (!Array.isArray(features)) return;
    features.forEach((f) => {
      if (!f || !f.geometry) return;
      allFeatures.push({
        type: 'Feature',
        properties: {
          ...(f.properties || {}),
          preset: presetKey,
          presetLabel: ROUTE_PRESET_CONFIG[presetKey].label
        },
        geometry: f.geometry
      });
    });
  });

  const segToggle = document.getElementById('layer-forest-segments');
  if (allFeatures.length === 0) {
    if (segToggle) segToggle.checked = false;
    return;
  }

  const segLayer = L.geoJSON(
    { type: 'FeatureCollection', features: allFeatures },
    {
      style: {
        color: '#d62728',
        dashArray: '4, 4',
        weight: 4,
        opacity: 0.9,
        lineCap: 'round',
        lineJoin: 'round'
      },
      onEachFeature: (feature, layer) => {
        const presetLabel = feature.properties?.presetLabel || 'Route';
        layer._fwInfoBound = true;
        layer.bindTooltip(
          `<strong>Forest-Crossing Segment</strong><br>${escapeHtml(presetLabel)}`,
          { sticky: true, direction: 'top' }
        );
        layer.on('click', (e) => {
          showLayerInfo('forest_segment', feature);
          e.originalEvent?.stopPropagation?.();
        });
      }
    }
  ).addTo(state.map);

  segLayer.bringToFront();
  state.layers.forestSegments = segLayer;
  if (segToggle) segToggle.checked = true;
}

function fitAllRouteBounds() {
  const activeLayers = PRESET_KEYS
    .map((k) => state.layers.routes[k])
    .filter(Boolean);

  if (activeLayers.length === 0) return;

  const bounds = L.featureGroup(activeLayers).getBounds();
  if (bounds && (typeof bounds.isValid !== 'function' || bounds.isValid())) {
    state.map.fitBounds(bounds, { padding: [50, 50], maxZoom: 12 });
  }
}

function selectRoutePreset(presetKey) {
  if (!PRESET_KEYS.includes(presetKey)) return;

  state.ui.selectedPreset = presetKey;
  persistSelectedPreset(presetKey);
  syncSegmentedPresetUI(presetKey);

  // Highlight selected route on map and dim the other two (U4)
  PRESET_KEYS.forEach((key) => {
    const layer = state.layers.routes[key];
    if (!layer) return;
    layer.setStyle(getRouteStyle(key, presetKey));
    if (key === presetKey && typeof layer.bringToFront === 'function') {
      layer.bringToFront();
    }
  });

  if (state.layers.forestSegments && state.map.hasLayer(state.layers.forestSegments)) {
    state.layers.forestSegments.bringToFront();
  }

  // Highlight selected column in comparison table (U6)
  const resultsDiv = document.getElementById('route-results');
  if (resultsDiv) {
    resultsDiv.querySelectorAll('.compare-preset-col').forEach((cell) => {
      cell.classList.toggle('is-selected', cell.dataset.preset === presetKey);
    });
  }

  // Sync corridor AOI to currently selected route for C2-C3 assessment
  const selectedRoute = getSelectedPresetRoute();
  if (selectedRoute?.geometry) {
    state.data.lastEcoRouteCorridor = buildRouteAoiGeometry(
      selectedRoute,
      null,
      null,
      getSelectedBufferWidthM()
    );
  }

  if (state.data.lastAssessmentPreset && state.data.lastAssessmentPreset !== presetKey) {
    abortAnalysisControllers();
    clearAssessmentOutputs();
  }
}

function buildSavingsBannerText(data) {
  const balanced = data?.balanced || {};
  const savings = data?.comparison?.savings?.balancedVsFastest || {
    extraKm: balanced.extraKmVsFastest ?? 0,
    forestSavedHa: balanced.forestSavedHaVsFastest ?? 0,
    forestReductionPct: balanced.forestReductionPctVsFastest ?? 0
  };

  const redPct = Number(savings.forestReductionPct) || 0;
  const savedHa = Number(savings.forestSavedHa) || 0;
  const extraKm = Number(savings.extraKm) || 0;
  const sign = extraKm >= 0 ? '+' : '';

  if (redPct > 0) {
    return `Balanced saves ${formatNumber(redPct, 1)}% forest (${formatNumber(savedHa, 1)} ha) at ${sign}${formatNumber(extraKm, 1)} km vs Fastest`;
  }
  if (Math.abs(extraKm) < 0.05 && Math.abs(savedHa) < 0.05) {
    return `Balanced matches Fastest (${formatNumber(balanced.distanceKm, 1)} km, ${formatNumber(balanced.forestCrossedHa, 1)} ha forest)`;
  }
  return `Balanced: ${formatNumber(redPct, 1)}% forest change at ${sign}${formatNumber(extraKm, 1)} km vs Fastest`;
}

function showRouteComparison(data) {
  const resultsDiv = document.getElementById('route-results');
  if (!resultsDiv) return;

  if (!data || !data.fastest || !data.balanced || !data.greenest) {
    resultsDiv.classList.add('hidden');
    return;
  }

  const routes = PRESET_KEYS.map((k) => ({ key: k, cfg: ROUTE_PRESET_CONFIG[k], data: data[k] }));
  const distances = routes.map((r) => Number(r.data.distanceKm)).filter(Number.isFinite);
  const forests = routes.map((r) => Number(r.data.forestCrossedHa)).filter(Number.isFinite);
  const minDistance = distances.length > 0 ? Math.min(...distances) : Infinity;
  const minForest = forests.length > 0 ? Math.min(...forests) : Infinity;

  const sampleFormula =
    data.balanced?.impactComponents?.formula ||
    data.fastest?.impactComponents?.formula ||
    '(forestHa + 2*protectedHa + 5*waterCrossings + slopePenalty) / distanceKm';

  const bannerText = buildSavingsBannerText(data);
  const methodStr = String(data.method || '');
  const methodLabel = methodStr === 'gee_detour_hansen'
    ? 'Method: GEE detour (Hansen)'
    : methodStr.startsWith('gee_detour')
      ? 'Method: GEE detour fallback'
      : `Method: Local A* comparison (auto knee weight: ${formatNumber(data.kneeWeight, 1)})`;

  const headerColsHtml = routes.map(({ key, cfg, data: r }) => {
    const isShortest = Number.isFinite(Number(r.distanceKm)) && Math.abs(Number(r.distanceKm) - minDistance) < 1e-6;
    const isLeastForest = Number.isFinite(Number(r.forestCrossedHa)) && Math.abs(Number(r.forestCrossedHa) - minForest) < 1e-6;
    const isSelected = key === state.ui.selectedPreset;

    const badges = [];
    if (key === 'balanced') {
      badges.push('<span class="metric-win-badge badge-recommended">Recommended</span>');
    }
    if (isShortest) {
      badges.push('<span class="metric-win-badge badge-shortest">Shortest</span>');
    }
    if (isLeastForest) {
      badges.push('<span class="metric-win-badge badge-forest">Least Forest</span>');
    }

    const subLabel = key === 'fastest'
      ? 'Terrain Only'
      : (key === 'balanced' ? 'Best Trade-off' : 'Forest Avoidance');

    return `
      <th scope="col" class="compare-preset-col${isSelected ? ' is-selected' : ''}" data-preset="${key}" tabindex="0" title="Click to highlight ${escapeHtml(cfg.label)}">
        <div class="compare-col-header">
          <span class="compare-col-name">
            <span class="segment-dot" style="background: ${cfg.color};"></span>
            <span>${escapeHtml(cfg.shortLabel)}</span>
          </span>
          <span class="compare-col-sub">${escapeHtml(subLabel)}</span>
          <div class="compare-badges">${badges.join('')}</div>
        </div>
      </th>
    `;
  }).join('');

  function buildMetricRow(labelHtml, renderCellFn) {
    const cells = routes.map(({ key, data: r }) => {
      const isSelected = key === state.ui.selectedPreset;
      return `<td class="compare-preset-col${isSelected ? ' is-selected' : ''}" data-preset="${key}">${renderCellFn(key, r)}</td>`;
    }).join('');
    return `<tr><td class="compare-metric-label">${labelHtml}</td>${cells}</tr>`;
  }

  const distanceRow = buildMetricRow('Distance', (_key, r) =>
    `<span class="compare-val">${formatNumber(r.distanceKm, 1)} km</span>`
  );

  const forestRow = buildMetricRow('Forest Crossed', (_key, r) =>
    `<span class="compare-val">${formatNumber(r.forestCrossedHa, 1)} ha</span>`
  );

  const extraDistRow = buildMetricRow('% Extra Dist.<br><span class="compare-subval">vs Fastest</span>', (key, r) => {
    if (key === 'fastest') {
      return '<span class="compare-val">0.0%</span><span class="compare-subval">Baseline</span>';
    }
    const pct = Number(r.extraPctVsFastest) || 0;
    const km = Number(r.extraKmVsFastest) || 0;
    const sign = km >= 0 ? '+' : '';
    return `<span class="compare-val">${sign}${formatNumber(pct, 1)}%</span><span class="compare-subval">${sign}${formatNumber(km, 1)} km</span>`;
  });

  const forestRedRow = buildMetricRow('% Forest Red.<br><span class="compare-subval">vs Fastest</span>', (key, r) => {
    if (key === 'fastest') {
      return '<span class="compare-val">0.0%</span><span class="compare-subval">Baseline</span>';
    }
    const pct = Number(r.forestReductionPctVsFastest) || 0;
    const saved = Number(r.forestSavedHaVsFastest) || 0;
    return `<span class="compare-val">${formatNumber(pct, 1)}%</span><span class="compare-subval">-${formatNumber(saved, 1)} ha</span>`;
  });

  // P3: Transparent impactComponents breakdown
  const impactInfoBadge = `<span class="impact-formula-info" title="Impact Score = ${escapeHtml(sampleFormula)}" aria-label="Impact formula: ${escapeHtml(sampleFormula)}">i</span>`;

  const protectedRow = buildMetricRow(`Protected Area ${impactInfoBadge}`, (_key, r) => {
    const val = r.impactComponents?.protectedHa ?? r.protectedCrossedHa ?? 0;
    return `<span class="compare-val">${formatNumber(val, 1)} ha</span>`;
  });

  const waterRow = buildMetricRow('Water Crossings', (_key, r) => {
    const val = r.impactComponents?.waterCrossings ?? r.waterCrossings ?? 0;
    return `<span class="compare-val">${formatNumber(val, 0)}</span>`;
  });

  const slopeRow = buildMetricRow('Slope Penalty', (_key, r) => {
    const pen = r.impactComponents?.slopePenalty ?? r.slopePenalty ?? 0;
    const deg = r.impactComponents?.meanSlopeDeg ?? r.meanSlopeDeg ?? 0;
    return `<span class="compare-val">${formatNumber(pen, 2)}</span><span class="compare-subval">${formatNumber(deg, 1)}° avg</span>`;
  });

  resultsDiv.innerHTML = `
    <div class="route-comparison-title">Multi-Preset Comparison</div>
    <div class="route-savings-banner">${escapeHtml(bannerText)}</div>
    <div class="route-method-note">${escapeHtml(methodLabel)}</div>
    <div class="compare-table-wrap">
      <table class="compare-table" aria-label="Route preset comparison">
        <thead>
          <tr>
            <th scope="col" class="compare-metric-col">Metric</th>
            ${headerColsHtml}
          </tr>
        </thead>
        <tbody>
          ${distanceRow}
          ${forestRow}
          ${extraDistRow}
          ${forestRedRow}
          ${protectedRow}
          ${waterRow}
          ${slopeRow}
        </tbody>
      </table>
    </div>
    <div class="tradeoff-chart-card">
      <div class="tradeoff-chart-header">
        <span class="tradeoff-chart-title">Distance vs Forest Trade-off</span>
        <span class="tradeoff-chart-sub">Pareto sweep</span>
      </div>
      <div class="tradeoff-chart-wrap">
        <canvas id="tradeoff-chart" aria-label="Distance versus forest crossed trade-off chart"></canvas>
      </div>
    </div>
  `;

  resultsDiv.classList.remove('hidden');

  // Wire clickable comparison columns (U6)
  resultsDiv.querySelectorAll('.compare-preset-col').forEach((cell) => {
    cell.addEventListener('click', () => {
      const preset = cell.dataset.preset;
      if (preset) selectRoutePreset(preset);
    });
    if (cell.tagName === 'TH') {
      cell.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          const preset = cell.dataset.preset;
          if (preset) selectRoutePreset(preset);
        }
      });
    }
  });

  renderTradeoffChart(data);
}

function renderTradeoffChart(data) {
  const canvas = document.getElementById('tradeoff-chart');
  if (!canvas || !data) return;

  const context = canvas.getContext('2d');
  if (!context) return;

  const dpr = window.devicePixelRatio || 1;
  const width = canvas.parentElement?.clientWidth || 350;
  const height = 200;
  canvas.width = Math.round(width * dpr);
  canvas.height = Math.round(height * dpr);
  context.setTransform(dpr, 0, 0, dpr, 0, 0);
  canvas.style.width = `${width}px`;
  canvas.style.height = `${height}px`;

  const rawSweep = Array.isArray(data.tradeoffSweep) ? data.tradeoffSweep : [];
  const sweepPoints = rawSweep
    .map((pt) => ({
      weight: Number(pt.weight),
      distanceKm: Number(pt.distance_km),
      forestHa: Number(pt.forest_ha)
    }))
    .filter((pt) => Number.isFinite(pt.distanceKm) && Number.isFinite(pt.forestHa))
    .sort((a, b) => a.weight - b.weight);

  const presetPoints = PRESET_KEYS
    .map((key) => {
      const r = data[key];
      if (!r) return null;
      const d = Number(r.distanceKm);
      const f = Number(r.forestCrossedHa);
      if (!Number.isFinite(d) || !Number.isFinite(f)) return null;
      return {
        key,
        label: key === 'balanced' ? 'Balanced (Knee)' : ROUTE_PRESET_CONFIG[key].shortLabel,
        color: ROUTE_PRESET_CONFIG[key].color,
        distanceKm: d,
        forestHa: f
      };
    })
    .filter(Boolean);

  const allPoints = [...sweepPoints, ...presetPoints];
  if (allPoints.length === 0) {
    context.fillStyle = '#848887';
    context.font = '12px sans-serif';
    context.textAlign = 'center';
    context.fillText('No trade-off curve data available', width / 2, height / 2);
    return;
  }

  const distVals = allPoints.map((p) => p.distanceKm);
  const forestVals = allPoints.map((p) => p.forestHa);

  let minD = Math.min(...distVals);
  let maxD = Math.max(...distVals);
  let minF = Math.min(...forestVals);
  let maxF = Math.max(...forestVals);

  const spanD = maxD - minD || Math.max(1, minD * 0.1);
  const spanF = maxF - minF || Math.max(1, minF * 0.1 || 10);
  minD = Math.max(0, minD - spanD * 0.12);
  maxD = maxD + spanD * 0.15;
  minF = Math.max(0, minF - spanF * 0.12);
  maxF = maxF + spanF * 0.16;

  const pad = { top: 18, right: 18, bottom: 34, left: 48 };
  const plotW = Math.max(60, width - pad.left - pad.right);
  const plotH = Math.max(60, height - pad.top - pad.bottom);

  const toX = (d) => pad.left + ((d - minD) / (maxD - minD || 1)) * plotW;
  const toY = (f) => pad.top + plotH - ((f - minF) / (maxF - minF || 1)) * plotH;

  // Grid & axes
  context.strokeStyle = '#e5e7eb';
  context.lineWidth = 1;
  for (let i = 0; i <= 3; i++) {
    const gy = pad.top + (plotH * i) / 3;
    context.beginPath();
    context.moveTo(pad.left, gy);
    context.lineTo(pad.left + plotW, gy);
    context.stroke();
  }

  context.strokeStyle = '#b8bcba';
  context.beginPath();
  context.moveTo(pad.left, pad.top);
  context.lineTo(pad.left, pad.top + plotH);
  context.lineTo(pad.left + plotW, pad.top + plotH);
  context.stroke();

  // Y ticks
  context.fillStyle = '#4a4e4d';
  context.font = '10px sans-serif';
  context.textAlign = 'right';
  context.textBaseline = 'middle';
  for (let i = 0; i <= 3; i++) {
    const fVal = minF + ((maxF - minF) * (3 - i)) / 3;
    const gy = pad.top + (plotH * i) / 3;
    context.fillText(fVal >= 1000 ? `${(fVal / 1000).toFixed(1)}k` : fVal.toFixed(0), pad.left - 6, gy);
  }

  // X ticks
  context.textAlign = 'center';
  context.textBaseline = 'top';
  for (let i = 0; i <= 3; i++) {
    const dVal = minD + ((maxD - minD) * i) / 3;
    const gx = pad.left + (plotW * i) / 3;
    context.fillText(dVal.toFixed(1), gx, pad.top + plotH + 5);
  }

  // Axis labels
  context.fillStyle = '#4a4e4d';
  context.font = '10px sans-serif';
  context.textAlign = 'center';
  context.fillText('Distance (km)', pad.left + plotW / 2, height - 11);

  context.save();
  context.translate(12, pad.top + plotH / 2);
  context.rotate(-Math.PI / 2);
  context.fillText('Forest (ha)', 0, 0);
  context.restore();

  // Pareto sweep polyline + small points (T2)
  if (sweepPoints.length > 0) {
    context.strokeStyle = '#64748b';
    context.lineWidth = 1.75;
    context.beginPath();
    sweepPoints.forEach((pt, idx) => {
      const x = toX(pt.distanceKm);
      const y = toY(pt.forestHa);
      if (idx === 0) context.moveTo(x, y);
      else context.lineTo(x, y);
    });
    context.stroke();

    context.fillStyle = '#94a3b8';
    sweepPoints.forEach((pt) => {
      const x = toX(pt.distanceKm);
      const y = toY(pt.forestHa);
      context.beginPath();
      context.arc(x, y, 2.8, 0, Math.PI * 2);
      context.fill();
    });
  }

  // Preset markers + labels (T4)
  presetPoints.forEach((pt, idx) => {
    const x = toX(pt.distanceKm);
    const y = toY(pt.forestHa);

    context.beginPath();
    context.arc(x, y, 6.5, 0, Math.PI * 2);
    context.fillStyle = pt.color;
    context.fill();
    context.lineWidth = 2;
    context.strokeStyle = '#ffffff';
    context.stroke();

    context.font = '600 10px sans-serif';
    context.fillStyle = '#181a19';
    const alignRight = x > pad.left + plotW * 0.65;
    context.textAlign = alignRight ? 'right' : 'left';
    context.textBaseline = 'bottom';
    const xOffset = alignRight ? -9 : 9;
    const yOffset = idx === 1 ? -7 : (idx === 2 ? 13 : -7);
    const clampedY = Math.max(pad.top + 11, Math.min(pad.top + plotH - 4, y + yOffset));
    context.fillText(pt.label, x + xOffset, clampedY);
  });
}

// ============================================
// C1-C3 Route Impact, Compliance & Change Panels
// ============================================
function clearAssessmentOutputs() {
  const impactResults = document.getElementById('impact-results');
  const complianceResults = document.getElementById('compliance-results');
  const routeChangeResults = document.getElementById('route-change-results');

  if (impactResults) {
    impactResults.replaceChildren();
    impactResults.classList.add('hidden');
  }
  if (complianceResults) {
    complianceResults.replaceChildren();
    complianceResults.classList.add('hidden');
  }
  if (routeChangeResults) {
    routeChangeResults.replaceChildren();
    routeChangeResults.classList.add('hidden');
  }
  state.data.lastImpactData = null;
  state.data.lastComplianceData = null;
  state.data.lastAssessmentPreset = null;
}

function resetAssessmentPanels() {
  const assessmentPanel = document.getElementById('route-assessment-panel');
  const boundaryError = document.getElementById('boundary-error');

  if (assessmentPanel) assessmentPanel.classList.add('hidden');
  if (boundaryError) {
    boundaryError.textContent = '';
    boundaryError.classList.add('hidden');
  }
  clearAssessmentOutputs();
}

function getSelectedBufferWidthM() {
  const select = document.getElementById('buffer-width-select');
  const val = select ? parseInt(select.value, 10) : 1000;
  return [500, 1000, 2000].includes(val) ? val : 1000;
}

function extractLineCoordinates(geometry) {
  if (!geometry) return [];
  if (geometry.type === 'LineString' && Array.isArray(geometry.coordinates)) {
    return geometry.coordinates;
  }
  if (geometry.type === 'MultiLineString' && Array.isArray(geometry.coordinates)) {
    return geometry.coordinates.flat();
  }
  if (geometry.type === 'Feature' && geometry.geometry) {
    return extractLineCoordinates(geometry.geometry);
  }
  return [];
}

function buildRouteAoiGeometry(routeOrData, startLonLat, endLonLat, bufferWidthM = 1000) {
  const pts = [];
  const geom = routeOrData?.geometry || routeOrData?.[state.ui.selectedPreset]?.geometry || routeOrData?.balanced?.geometry;
  const coords = extractLineCoordinates(geom);
  coords.forEach((c) => {
    if (Array.isArray(c) && c.length >= 2) pts.push(c);
  });
  if (Array.isArray(startLonLat) && startLonLat.length >= 2) pts.push(startLonLat);
  if (Array.isArray(endLonLat) && endLonLat.length >= 2) pts.push(endLonLat);

  if (pts.length === 0) return null;

  let minLon = Infinity;
  let maxLon = -Infinity;
  let minLat = Infinity;
  let maxLat = -Infinity;
  pts.forEach(([lon, lat]) => {
    if (Number.isFinite(lon) && Number.isFinite(lat)) {
      if (lon < minLon) minLon = lon;
      if (lon > maxLon) maxLon = lon;
      if (lat < minLat) minLat = lat;
      if (lat > maxLat) maxLat = lat;
    }
  });

  if (!Number.isFinite(minLon)) return null;

  const padDeg = Math.max((bufferWidthM || 1000) / 111000, 0.01);
  const w = Math.max(68.0, minLon - padDeg);
  const e = Math.min(98.0, maxLon + padDeg);
  const s = Math.max(6.0, minLat - padDeg);
  const n = Math.min(38.0, maxLat + padDeg);

  return {
    type: 'Polygon',
    coordinates: [[[w, s], [e, s], [e, n], [w, n], [w, s]]]
  };
}

function parseOptionalApprovedBoundary(rawOverride = null) {
  const input = document.getElementById('approved-boundary-input');
  const raw = rawOverride !== null
    ? String(rawOverride).trim()
    : (input ? input.value.trim() : '');
  if (!raw) return { valid: true, geometry: null };

  let parsed;
  try {
    parsed = JSON.parse(raw);
  } catch (err) {
    return { valid: false, error: 'Approved boundary must be valid GeoJSON.' };
  }

  if (!parsed || typeof parsed !== 'object') {
    return { valid: false, error: 'Approved boundary must be a GeoJSON object.' };
  }

  if (parsed.type === 'Polygon' || parsed.type === 'MultiPolygon') {
    if (!Array.isArray(parsed.coordinates) || parsed.coordinates.length === 0) {
      return { valid: false, error: 'Boundary geometry is missing coordinates.' };
    }
    return { valid: true, geometry: parsed };
  }

  if (parsed.type === 'Feature') {
    if (
      !parsed.geometry ||
      !['Polygon', 'MultiPolygon'].includes(parsed.geometry.type) ||
      !Array.isArray(parsed.geometry.coordinates) ||
      parsed.geometry.coordinates.length === 0
    ) {
      return { valid: false, error: 'Feature must contain a Polygon or MultiPolygon geometry.' };
    }
    return { valid: true, geometry: parsed.geometry };
  }

  if (parsed.type === 'FeatureCollection') {
    if (!Array.isArray(parsed.features) || parsed.features.length === 0) {
      return { valid: false, error: 'FeatureCollection must contain at least one Polygon or MultiPolygon feature.' };
    }
    const allPolygonsValid = parsed.features.every((feat) => (
      feat &&
      feat.type === 'Feature' &&
      feat.geometry &&
      ['Polygon', 'MultiPolygon'].includes(feat.geometry.type) &&
      Array.isArray(feat.geometry.coordinates) &&
      feat.geometry.coordinates.length > 0
    ));
    if (!allPolygonsValid) {
      return { valid: false, error: 'FeatureCollection features must all contain valid Polygon or MultiPolygon geometries.' };
    }
    return { valid: true, geometry: parsed };
  }

  return { valid: false, error: 'Unsupported GeoJSON type. Use Polygon, MultiPolygon, Feature, or FeatureCollection.' };
}

async function runImpactAndCompliance() {
  const selectedRoute = getSelectedPresetRoute();
  if (!selectedRoute || !selectedRoute.geometry) return;

  const boundaryCheck = parseOptionalApprovedBoundary();
  const boundaryErrEl = document.getElementById('boundary-error');
  if (!boundaryCheck.valid) {
    if (boundaryErrEl) {
      boundaryErrEl.textContent = boundaryCheck.error;
      boundaryErrEl.classList.remove('hidden');
    }
    return;
  }
  if (boundaryErrEl) {
    boundaryErrEl.textContent = '';
    boundaryErrEl.classList.add('hidden');
  }

  if (state.controllers.impact) state.controllers.impact.abort();
  if (state.controllers.compliance) state.controllers.compliance.abort();

  const impactController = new AbortController();
  const complianceController = new AbortController();
  state.controllers.impact = impactController;
  state.controllers.compliance = complianceController;
  const impactReqId = ++state.impactRequestId;
  const complianceReqId = ++state.complianceRequestId;
  state.data.lastAssessmentPreset = state.ui.selectedPreset;

  const assessBtn = document.getElementById('assess-impact-compliance-btn');
  const impactContainer = document.getElementById('impact-results');
  const complianceContainer = document.getElementById('compliance-results');

  if (assessBtn) {
    assessBtn.disabled = true;
    assessBtn.textContent = 'Assessing...';
  }

  const corridorWidthM = getSelectedBufferWidthM();
  const aoiGeometry =
    state.data.lastEcoRouteCorridor ||
    buildRouteAoiGeometry(selectedRoute, null, null, corridorWidthM);
  const routeCoords = extractLineCoordinates(selectedRoute.geometry);
  const hasRouteCoords = Array.isArray(routeCoords) && routeCoords.length >= 2;

  if (impactContainer) {
    impactContainer.replaceChildren(createEl('div', 'assessment-card', 'Computing ecological impact...'));
    impactContainer.classList.remove('hidden');
  }
  if (complianceContainer) {
    complianceContainer.replaceChildren(createEl('div', 'assessment-card', 'Checking boundary compliance evidence...'));
    complianceContainer.classList.remove('hidden');
  }

  const impactPromise = fetch(`${CONFIG.apiBase}/impact`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    signal: impactController.signal,
    body: JSON.stringify({
      aoi_geometry: hasRouteCoords ? null : aoiGeometry,
      route_coords: hasRouteCoords ? routeCoords : null,
      year_before: 2019,
      year_after: 2024,
      corridor_width_m: corridorWidthM
    })
  }).then(async (res) => {
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || 'Impact assessment failed');
    }
    return res.json();
  });

  const compliancePromise = fetch(`${CONFIG.apiBase}/compliance`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    signal: complianceController.signal,
    body: JSON.stringify({
      alignment_or_aoi: selectedRoute.geometry,
      approved_boundary: boundaryCheck.geometry,
      buffer_width_m: corridorWidthM,
      year_before: 2019,
      year_after: 2024
    })
  }).then(async (res) => {
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || 'Compliance check failed');
    }
    return res.json();
  });

  const [impactOutcome, complianceOutcome] = await Promise.allSettled([impactPromise, compliancePromise]);

  if (state.controllers.impact === impactController) state.controllers.impact = null;
  if (state.controllers.compliance === complianceController) state.controllers.compliance = null;

  if (impactReqId === state.impactRequestId && !impactController.signal.aborted && impactContainer) {
    if (impactOutcome.status === 'fulfilled') {
      state.data.lastImpactData = impactOutcome.value;
      renderImpactResults(impactContainer, impactOutcome.value);
    } else if (impactOutcome.reason?.name !== 'AbortError') {
      renderInlineAssessmentError(impactContainer, `Impact assessment error: ${impactOutcome.reason?.message || 'Request failed'}`);
    }
  }

  if (complianceReqId === state.complianceRequestId && !complianceController.signal.aborted && complianceContainer) {
    if (complianceOutcome.status === 'fulfilled') {
      state.data.lastComplianceData = complianceOutcome.value;
      renderComplianceResults(complianceContainer, complianceOutcome.value);
    } else if (complianceOutcome.reason?.name !== 'AbortError') {
      renderInlineAssessmentError(complianceContainer, `Compliance review error: ${complianceOutcome.reason?.message || 'Request failed'}`);
    }
  }

  if (assessBtn && impactReqId === state.impactRequestId) {
    assessBtn.disabled = false;
    assessBtn.textContent = 'Assess Impact & Compliance';
  }
}

function renderInlineAssessmentError(container, message) {
  const errDiv = createEl('div', 'inline-error', message);
  container.replaceChildren(errDiv);
  container.classList.remove('hidden');
}

function renderImpactResults(container, data) {
  const card = createEl('div', 'assessment-card');
  const header = createEl('div', 'assessment-header');
  header.append(createEl('h4', null, 'Ecological Impact (C3)'));

  const rawRisk = String(data?.riskLevel || 'unknown').trim();
  const normalizedRisk = rawRisk.toLowerCase();
  const allowedRiskClass = ['low', 'moderate', 'medium', 'high', 'critical'].includes(normalizedRisk)
    ? `risk-${normalizedRisk}`
    : 'source-pill';
  header.append(createEl('span', `status-badge ${allowedRiskClass}`, rawRisk));

  const grid = createEl('div', 'assessment-grid');
  grid.append(
    createMetricNode('Risk Score', formatNumber(data?.ecologicalRiskScore, 1)),
    createMetricNode('Forest Lost', `${formatNumber(data?.forestAreaLostHa)} ha`),
    createMetricNode('Patches Created', formatNumber(data?.patchesCreated)),
    createMetricNode('Mean Patch Δ', `${formatNumber(data?.meanPatchSizeDeltaHa, 2)} ha`)
  );

  const paRow = createEl('div', 'assessment-list-row');
  paRow.append(
    createEl('strong', null, 'Protected Areas Crossed: '),
    document.createTextNode(formatCrossedItems(data?.protectedAreasCrossed))
  );

  const ecoRow = createEl('div', 'assessment-list-row');
  ecoRow.append(
    createEl('strong', null, 'Ecoregions Crossed: '),
    document.createTextNode(formatCrossedItems(data?.ecoregionsCrossed))
  );

  card.append(header, grid, paRow, ecoRow);
  container.replaceChildren(card);
  container.classList.remove('hidden');
}

function renderComplianceResults(container, data) {
  const card = createEl('div', 'assessment-card');
  const header = createEl('div', 'assessment-header');
  header.append(createEl('h4', null, 'Compliance Evidence (C2)'));

  const rawStatus = String(data?.complianceStatus || 'for_review').trim();
  const statusLower = rawStatus.toLowerCase();
  const statusClass = statusLower.includes('within') || statusLower === 'compliant' || statusLower === 'ok'
    ? 'status-ok'
    : (statusLower.includes('outside') || statusLower.includes('flag') || statusLower.includes('exceed')
      ? 'status-flag'
      : 'status-review');
  header.append(createEl('span', `status-badge ${statusClass}`, rawStatus.replace(/_/g, ' ')));

  const sourceRaw = String(data?.boundarySource || 'buffer_fallback');
  const sourceLabel = sourceRaw === 'approved_boundary'
    ? 'Approved boundary (official GeoJSON)'
    : 'Buffer fallback (around alignment)';

  const sourceRow = createEl('div', 'assessment-list-row');
  sourceRow.style.marginTop = '0';
  sourceRow.style.paddingTop = '0';
  sourceRow.style.borderTop = 'none';
  sourceRow.style.marginBottom = '8px';
  sourceRow.append(
    createEl('strong', null, 'Boundary Source: '),
    document.createTextNode(`${sourceLabel} [${sourceRaw}]`)
  );

  const bufferLabel =
    data?.bufferWidthM !== null && data?.bufferWidthM !== undefined
      ? `${formatNumber(data.bufferWidthM, 0)} m`
      : 'Official boundary';

  const grid = createEl('div', 'assessment-grid');
  grid.append(
    createMetricNode('Outside Boundary', `${formatNumber(data?.outsideBoundaryHa)} ha`),
    createMetricNode('Outside Share', `${formatNumber(data?.outsidePct, 1)}%`),
    createMetricNode('Total Clearing', `${formatNumber(data?.totalClearingHa)} ha`),
    createMetricNode('Inside Boundary', `${formatNumber(data?.insideBoundaryHa)} ha`),
    createMetricNode('Buffer Width', bufferLabel)
  );

  const metaRow = createEl(
    'div',
    'assessment-meta',
    `CRS: ${data?.crs || 'EPSG:4326'} · Resolution: ${formatNumber(data?.resolutionM, 0)} m`
  );

  const disclaimerText =
    data?.disclaimer ||
    'Compliance indicators represent satellite-derived evidence for review, not legal findings.';
  const disclaimerEl = createEl('div', 'assessment-disclaimer', disclaimerText);

  card.append(header, sourceRow, grid, metaRow, disclaimerEl);
  container.replaceChildren(card);
  container.classList.remove('hidden');
}

function getSelectedRegionTarget() {
  if (state.ui.selectedDistrict) {
    const props = state.ui.selectedDistrict.feature?.properties || {};
    const regionName = props.ADM2_NAME || props.NAME_2 || null;
    const stateProps = state.ui.selectedState?.feature?.properties || {};
    const stateName = props.ADM1_NAME || stateProps.ADM1_NAME || stateProps.NAME_1 || null;
    if (regionName) {
      return {
        region_type: 'district',
        region_name: regionName,
        state_name: stateName
      };
    }
  }
  if (state.ui.selectedState) {
    const props = state.ui.selectedState.feature?.properties || {};
    const regionName = props.ADM1_NAME || props.NAME_1 || null;
    if (regionName) {
      return {
        region_type: 'state',
        region_name: regionName,
        state_name: null
      };
    }
  }
  return null;
}

function getSelectedRegionGeometry() {
  return (
    state.ui.selectedDistrict?.feature?.geometry ||
    state.ui.selectedState?.feature?.geometry ||
    null
  );
}

async function runRegionChangeDetection() {
  const regionTarget = getSelectedRegionTarget();
  const geometry = regionTarget ? null : state.data.lastEcoRouteCorridor;
  const yearBeforeInput = document.getElementById('change-year-before');
  const yearAfterInput = document.getElementById('change-year-after');
  const btn = document.getElementById('detect-clearings-btn');
  const errorEl = document.getElementById('change-error');
  const resultsEl = document.getElementById('change-results');

  const yearBefore = parseInt(yearBeforeInput?.value || '2019', 10);
  const yearAfter = parseInt(yearAfterInput?.value || '2024', 10);

  await executeChangeDetection({
    regionTarget,
    geometry,
    yearBefore,
    yearAfter,
    buttonEl: btn,
    defaultBtnLabel: 'Detect Clearings & Roads',
    errorEl,
    resultsEl
  });
}

async function runCorridorChangeDetection() {
  const selectedRoute = getSelectedPresetRoute();
  const geometry =
    state.data.lastEcoRouteCorridor ||
    buildRouteAoiGeometry(selectedRoute, null, null, getSelectedBufferWidthM());
  const btn = document.getElementById('detect-corridor-clearings-btn');
  const resultsEl = document.getElementById('route-change-results');
  state.data.lastAssessmentPreset = state.ui.selectedPreset;

  await executeChangeDetection({
    regionTarget: null,
    geometry,
    yearBefore: 2019,
    yearAfter: 2024,
    buttonEl: btn,
    defaultBtnLabel: 'Detect Clearings & Roads (2019–2024)',
    errorEl: null,
    resultsEl
  });
}

async function executeChangeDetection({
  regionTarget = null,
  geometry = null,
  yearBefore,
  yearAfter,
  buttonEl,
  defaultBtnLabel,
  errorEl,
  resultsEl
}) {
  if (errorEl) {
    errorEl.textContent = '';
    errorEl.classList.add('hidden');
  }

  if (!regionTarget && !geometry) {
    const msg = 'Select a state, district, or generate routes first.';
    if (errorEl) {
      errorEl.textContent = msg;
      errorEl.classList.remove('hidden');
    } else if (resultsEl) {
      renderInlineAssessmentError(resultsEl, msg);
    }
    return;
  }

  if (!Number.isInteger(yearBefore) || !Number.isInteger(yearAfter) ||
      yearBefore < 2015 || yearAfter > 2024 || yearBefore >= yearAfter) {
    const msg = 'Enter valid reference years (2015–2024, Year Before < Year After).';
    if (errorEl) {
      errorEl.textContent = msg;
      errorEl.classList.remove('hidden');
    } else if (resultsEl) {
      renderInlineAssessmentError(resultsEl, msg);
    }
    return;
  }

  if (state.controllers.change) {
    state.controllers.change.abort();
  }
  const controller = new AbortController();
  state.controllers.change = controller;
  const reqId = ++state.changeRequestId;

  if (buttonEl) {
    buttonEl.disabled = true;
    buttonEl.textContent = 'Detecting...';
  }
  if (resultsEl) {
    resultsEl.replaceChildren(createEl('div', 'assessment-card', 'Analyzing clearings and linear roads...'));
    resultsEl.classList.remove('hidden');
  }

  const requestBody = regionTarget
    ? {
        region_type: regionTarget.region_type,
        region_name: regionTarget.region_name,
        state_name: regionTarget.state_name,
        year_before: yearBefore,
        year_after: yearAfter
      }
    : {
        geometry,
        year_before: yearBefore,
        year_after: yearAfter
      };

  try {
    const response = await fetch(`${CONFIG.apiBase}/change`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      signal: controller.signal,
      body: JSON.stringify(requestBody)
    });

    if (!response.ok) {
      const err = await response.json().catch(() => ({}));
      throw new Error(err.detail || 'Change detection failed');
    }

    const data = await response.json();
    if (controller.signal.aborted || reqId !== state.changeRequestId) return;

    state.data.lastChangeData = data;
    if (resultsEl) {
      renderChangeResults(resultsEl, data, yearBefore, yearAfter);
    }
    renderClearingsLayer(data.clearingsGeoJson, yearBefore, yearAfter);
  } catch (error) {
    if (error.name === 'AbortError' || reqId !== state.changeRequestId) return;
    const msg = `Change detection error: ${error.message || 'Request failed'}`;
    if (errorEl) {
      errorEl.textContent = msg;
      errorEl.classList.remove('hidden');
      if (resultsEl) resultsEl.classList.add('hidden');
    } else if (resultsEl) {
      renderInlineAssessmentError(resultsEl, msg);
    }
  } finally {
    if (state.controllers.change === controller) {
      state.controllers.change = null;
    }
    if (buttonEl && reqId === state.changeRequestId) {
      buttonEl.disabled = false;
      buttonEl.textContent = defaultBtnLabel;
    }
  }
}

function renderChangeResults(container, data, yearBefore, yearAfter) {
  const card = createEl('div', 'assessment-card');
  const header = createEl('div', 'assessment-header');
  header.append(createEl('h4', null, `Detected Clearings (${yearBefore}–${yearAfter})`));

  const grid = createEl('div', 'assessment-grid');
  grid.append(
    createMetricNode('Total Clearing', `${formatNumber(data?.clearingAreaHa)} ha`),
    createMetricNode('Linear / Road', `${formatNumber(data?.linearClearingHa)} ha`),
    createMetricNode('Clearing Patches', formatNumber(data?.patchCount)),
    createMetricNode('Linear Patches', formatNumber(data?.linearPatchCount))
  );

  const metaRow = createEl(
    'div',
    'assessment-meta',
    `CRS: ${data?.crs || 'EPSG:4326'} · Resolution: ${formatNumber(data?.resolutionM, 0)} m`
  );

  card.append(header, grid, metaRow);

  const features = Array.isArray(data?.clearingsGeoJson?.features)
    ? data.clearingsGeoJson.features
    : [];
  const topPatches = [...features]
    .sort((a, b) => Number(b?.properties?.areaHa ?? b?.properties?.area_ha ?? 0) - Number(a?.properties?.areaHa ?? a?.properties?.area_ha ?? 0))
    .slice(0, 5);

  if (topPatches.length > 0) {
    const patchSection = createEl('div', 'clearing-patch-section');
    patchSection.append(createEl('div', 'clearing-patch-title', 'Top Flagged Patches'));
    const list = createEl('ul', 'clearing-patch-list');

    topPatches.forEach((feat, idx) => {
      const props = feat?.properties || {};
      const areaHa = props.areaHa ?? props.area_ha;
      const isLinear = isLinearClearing(props);
      const item = createEl('li', 'clearing-patch-item');

      const labelWrap = createEl('span', 'clearing-patch-label');
      const patchId = props.patch_id !== undefined && props.patch_id !== null ? `#${props.patch_id}` : `#${idx + 1}`;
      labelWrap.textContent = `Patch ${patchId} · ${formatNumber(areaHa, 2)} ha`;

      const badge = createEl(
        'span',
        `status-badge ${isLinear ? 'patch-badge-linear' : 'patch-badge-patch'}`,
        isLinear ? 'Linear / Road' : 'Non-linear'
      );

      item.append(labelWrap, badge);
      list.append(item);
    });

    patchSection.append(list);
    card.append(patchSection);
  }

  container.replaceChildren(card);
  container.classList.remove('hidden');
}

function clearClearingsLayer() {
  if (state.layers.clearings) {
    state.map.removeLayer(state.layers.clearings);
    state.layers.clearings = null;
  }
  const clearingsToggle = document.getElementById('layer-clearings');
  if (clearingsToggle) clearingsToggle.checked = false;
  state.data.lastChangeData = null;
}

function renderClearingsLayer(clearingsGeoJson, yearBefore = 2019, yearAfter = 2024) {
  if (state.layers.clearings) {
    state.map.removeLayer(state.layers.clearings);
    state.layers.clearings = null;
  }

  const clearingsToggle = document.getElementById('layer-clearings');
  const features = Array.isArray(clearingsGeoJson?.features) ? clearingsGeoJson.features : [];

  if (!clearingsGeoJson || features.length === 0) {
    if (clearingsToggle) clearingsToggle.checked = false;
    return;
  }

  const clearingsLayer = L.geoJSON(clearingsGeoJson, {
    style: (feature) => {
      const isLinear = isLinearClearing(feature?.properties);
      return {
        color: isLinear ? '#b91c1c' : '#d97706',
        fillColor: isLinear ? '#ef4444' : '#f59e0b',
        weight: 2,
        opacity: 0.9,
        fillOpacity: 0.45
      };
    },
    onEachFeature: (feature, layer) => {
      feature.properties = {
        ...(feature.properties || {}),
        yearBefore,
        yearAfter
      };
      layer._fwInfoBound = true;
      layer.on('click', (e) => {
        showLayerInfo('clearing', feature);
        e.originalEvent?.stopPropagation?.();
      });
    }
  }).addTo(state.map);

  state.layers.clearings = clearingsLayer;
  if (clearingsToggle) clearingsToggle.checked = true;
}

function clearRoute() {
  abortRouteAnalysisControllers();
  resetAssessmentPanels();
  clearClearingsLayer();
  clearRouteError();
  state.data.lastRouteData = null;
  state.data.lastEcoRouteCorridor = null;

  if (state.layers.startMarker) {
    state.map.removeLayer(state.layers.startMarker);
    state.layers.startMarker = null;
  }
  if (state.layers.endMarker) {
    state.map.removeLayer(state.layers.endMarker);
    state.layers.endMarker = null;
  }

  PRESET_KEYS.forEach((key) => {
    if (state.layers.routes[key]) {
      state.map.removeLayer(state.layers.routes[key]);
      state.layers.routes[key] = null;
    }
    const cb = document.getElementById(ROUTE_PRESET_CONFIG[key].layerCheckboxId);
    if (cb) cb.checked = false;
  });

  if (state.layers.forestSegments) {
    state.map.removeLayer(state.layers.forestSegments);
    state.layers.forestSegments = null;
  }
  const segToggle = document.getElementById('layer-forest-segments');
  if (segToggle) segToggle.checked = false;

  const startInput = document.getElementById('start-point');
  const endInput = document.getElementById('end-point');
  startInput.value = '';
  startInput.removeAttribute('data-lat');
  startInput.removeAttribute('data-lng');
  endInput.value = '';
  endInput.removeAttribute('data-lat');
  endInput.removeAttribute('data-lng');

  document.getElementById('generate-route').disabled = true;
  document.getElementById('clear-route').disabled = true;

  const resultsDiv = document.getElementById('route-results');
  resultsDiv.replaceChildren();
  resultsDiv.classList.add('hidden');

  const routeLayersGroup = document.getElementById('route-layers-group');
  if (routeLayersGroup) {
    routeLayersGroup.hidden = true;
    routeLayersGroup.style.display = 'none';
  }
}

// ============================================
// Layer Control
// ============================================
function initLayerTool() {
  const toggleBtn = document.getElementById('toggle-layers');
  const layerTool = document.getElementById('layer-tool');
  const closeBtn = document.getElementById('close-layers');

  toggleBtn.addEventListener('click', () => {
    state.ui.layerToolOpen = !state.ui.layerToolOpen;
    layerTool.classList.toggle('hidden', !state.ui.layerToolOpen);
    toggleBtn.setAttribute('aria-expanded', String(state.ui.layerToolOpen));

    if (state.ui.layerToolOpen && state.ui.routeToolOpen) {
      state.ui.routeToolOpen = false;
      document.getElementById('route-tool').classList.add('hidden');
      document.getElementById('toggle-route').setAttribute('aria-expanded', 'false');
    }
  });

  closeBtn.addEventListener('click', () => {
    state.ui.layerToolOpen = false;
    layerTool.classList.add('hidden');
    toggleBtn.setAttribute('aria-expanded', 'false');
  });

  document.getElementById('layer-base').addEventListener('change', (e) => {
    if (e.target.checked) state.layers.base.addTo(state.map);
    else state.map.removeLayer(state.layers.base);
  });

  document.getElementById('layer-forest').addEventListener('change', (e) => {
    if (e.target.checked) state.layers.forestCover.addTo(state.map);
    else state.map.removeLayer(state.layers.forestCover);
  });

  document.getElementById('layer-loss').addEventListener('change', (e) => {
    if (e.target.checked) state.layers.forestLoss.addTo(state.map);
    else state.map.removeLayer(state.layers.forestLoss);
  });

  document.getElementById('layer-states').addEventListener('change', (e) => {
    if (e.target.checked && state.layers.states) state.layers.states.addTo(state.map);
    else if (state.layers.states) state.map.removeLayer(state.layers.states);
  });

  document.getElementById('layer-districts').addEventListener('change', (e) => {
    if (e.target.checked && state.layers.districts) state.layers.districts.addTo(state.map);
    else if (state.layers.districts) state.map.removeLayer(state.layers.districts);
  });

  // Wave 3 route layer checkboxes (U3, U7)
  PRESET_KEYS.forEach((key) => {
    const cb = document.getElementById(ROUTE_PRESET_CONFIG[key].layerCheckboxId);
    if (!cb) return;
    cb.addEventListener('change', (e) => {
      const layer = state.layers.routes[key];
      if (!layer) return;
      if (e.target.checked) layer.addTo(state.map);
      else state.map.removeLayer(layer);
    });
  });

  const forestSegCb = document.getElementById('layer-forest-segments');
  if (forestSegCb) {
    forestSegCb.addEventListener('change', (e) => {
      const layer = state.layers.forestSegments;
      if (!layer) return;
      if (e.target.checked) {
        layer.addTo(state.map);
        layer.bringToFront();
      } else {
        state.map.removeLayer(layer);
      }
    });
  }

  // Detected clearings layer toggle (C1)
  const clearingsToggle = document.getElementById('layer-clearings');
  if (clearingsToggle) {
    clearingsToggle.addEventListener('change', (e) => {
      if (e.target.checked) {
        if (state.layers.clearings) {
          state.layers.clearings.addTo(state.map);
        } else if (getSelectedRegionTarget() || getSelectedRegionGeometry() || state.data.lastEcoRouteCorridor) {
          runRegionChangeDetection();
        } else {
          e.target.checked = false;
          const infoDiv = document.getElementById('layer-info');
          if (infoDiv) {
            infoDiv.replaceChildren(
              createEl('p', 'placeholder', 'Select a state/district or generate routes, then run Detect Clearings & Roads.')
            );
          }
        }
      } else if (state.layers.clearings) {
        state.map.removeLayer(state.layers.clearings);
      }
    });
  }

  setupLayerClickHandlers();
}

function setupLayerClickHandlers() {
  if (state.layers.states) {
    state.layers.states.eachLayer(layer => {
      if (layer._fwInfoBound) return;
      layer._fwInfoBound = true;
      layer.on('click', (e) => {
        showLayerInfo('state', layer.feature);
        e.originalEvent?.stopPropagation?.();
      });
    });
  }

  if (state.layers.districts) {
    state.layers.districts.eachLayer(layer => {
      if (layer._fwInfoBound) return;
      layer._fwInfoBound = true;
      layer.on('click', (e) => {
        showLayerInfo('district', layer.feature);
        e.originalEvent?.stopPropagation?.();
      });
    });
  }
}

function showLayerInfo(type, feature) {
  const infoDiv = document.getElementById('layer-info');
  if (!infoDiv) return;

  const props = feature?.properties || {};
  const name = props.ADM1_NAME || props.ADM2_NAME ||
               props.NAME_1 || props.NAME_2 || 'Unknown';

  let html = '';

  if (type === 'state' || type === 'district') {
    const safeName = escapeHtml(name);
    const regionLabel = type === 'state' ? 'State' : 'District';
    const rawArea = props.forestAreaHa;
    const hasArea = type === 'district' && rawArea !== null && rawArea !== undefined && rawArea !== '' && Number.isFinite(Number(rawArea));
    html = `
      <div class="layer-detail">
        <h5>${safeName} (${regionLabel})</h5>
        ${hasArea ? `
        <div class="detail-row">
          <span class="detail-label">Forest Cover</span>
          <span class="detail-value">${formatNumber(rawArea)} ha</span>
        </div>` : ''}
        <div class="detail-row">
          <span class="detail-label">Click for metrics</span>
          <span class="detail-value">→</span>
        </div>
        <p style="margin-top: 8px; font-size: 0.8rem; color: var(--text-muted);">
          Click on the map to load forest metrics for this region
        </p>
      </div>
    `;
  } else if (type === 'route') {
    const presetKey = PRESET_KEYS.includes(props.preset) ? props.preset : state.ui.selectedPreset;
    const cfg = ROUTE_PRESET_CONFIG[presetKey];
    const routeObj = state.data.lastRouteData?.[presetKey] || props;
    const deltaText = presetKey === 'fastest'
      ? 'Baseline'
      : `+${formatNumber(routeObj.extraKmVsFastest, 1)} km`;

    html = `
      <div class="layer-detail">
        <h5><span class="segment-dot" style="background: ${cfg.color}; margin-right: 6px;"></span>${escapeHtml(cfg.label)}</h5>
        <div class="detail-row">
          <span class="detail-label">Distance</span>
          <span class="detail-value">${formatNumber(routeObj.distanceKm, 1)} km</span>
        </div>
        <div class="detail-row">
          <span class="detail-label">Forest Crossed</span>
          <span class="detail-value">${formatNumber(routeObj.forestCrossedHa, 1)} ha</span>
        </div>
        <div class="detail-row">
          <span class="detail-label">vs Fastest</span>
          <span class="detail-value">${escapeHtml(deltaText)}</span>
        </div>
        <div class="detail-row">
          <span class="detail-label">Protected Area</span>
          <span class="detail-value">${formatNumber(routeObj.impactComponents?.protectedHa ?? routeObj.protectedCrossedHa ?? 0, 1)} ha</span>
        </div>
      </div>
    `;
  } else if (type === 'forest_segment') {
    html = `
      <div class="layer-detail">
        <h5>Forest-Crossing Segment</h5>
        <div class="detail-row">
          <span class="detail-label">Route Preset</span>
          <span class="detail-value">${escapeHtml(props.presetLabel || 'Route')}</span>
        </div>
        <p style="margin-top: 8px; font-size: 0.8rem; color: var(--text-muted);">
          Red dashed segment indicates corridor intersection with forested grid cells.
        </p>
      </div>
    `;
  } else if (type === 'clearing') {
    const areaHa = props.areaHa ?? props.area_ha;
    const kind = isLinearClearing(props) ? 'Linear / Road Clearing' : 'Clearing Patch';
    const yrRange = `${escapeHtml(props.yearBefore ?? 2019)}–${escapeHtml(props.yearAfter ?? 2024)}`;
    html = `
      <div class="layer-detail">
        <h5>${escapeHtml(kind)}</h5>
        <div class="detail-row">
          <span class="detail-label">Period</span>
          <span class="detail-value">${yrRange}</span>
        </div>
        <div class="detail-row">
          <span class="detail-label">Area</span>
          <span class="detail-value">${formatNumber(areaHa)} ha</span>
        </div>
      </div>
    `;
  } else {
    html = '<p class="placeholder">No details available for this layer</p>';
  }

  infoDiv.innerHTML = html;
}

function refreshLayerClickHandlers() {
  setupLayerClickHandlers();
}

// ============================================
// UI Initialization & Legend
// ============================================
function initUI() {
  document.getElementById('close-pane').addEventListener('click', () => {
    if (state.controllers.metrics) {
      state.controllers.metrics.abort();
      state.controllers.metrics = null;
    }
    if (state.controllers.trend) {
      state.controllers.trend.abort();
      state.controllers.trend = null;
    }
    if (state.controllers.change) {
      state.controllers.change.abort();
      state.controllers.change = null;
    }
    state.metricsRequestId++;
    state.trendRequestId++;
    state.changeRequestId++;

    document.getElementById('left-pane').classList.add('hidden');
    const changePanel = document.getElementById('change-detection-panel');
    if (changePanel) changePanel.classList.add('hidden');
    state.ui.leftPaneOpen = false;
    clearClearingsLayer();
    const detectBtn = document.getElementById('detect-clearings-btn');
    if (detectBtn) {
      detectBtn.disabled = false;
      detectBtn.textContent = 'Detect Clearings & Roads';
    }

    if (state.ui.selectedState) {
      state.ui.selectedState.setStyle(stateStyle(state.ui.selectedState.feature));
      state.ui.selectedState = null;
    }
    if (state.ui.selectedDistrict) {
      state.ui.selectedDistrict.setStyle(districtStyle(state.ui.selectedDistrict.feature));
      state.ui.selectedDistrict = null;
    }
  });

  const detectBtn = document.getElementById('detect-clearings-btn');
  if (detectBtn) {
    detectBtn.addEventListener('click', runRegionChangeDetection);
  }

  document.getElementById('zoom-in').addEventListener('click', () => {
    state.map.zoomIn();
  });
  document.getElementById('zoom-out').addEventListener('click', () => {
    state.map.zoomOut();
  });

  const legendToggle = document.getElementById('toggle-legend');
  const legendDropdown = document.getElementById('legend-dropdown');
  legendToggle.addEventListener('click', () => {
    const isHidden = legendDropdown.classList.toggle('hidden');
    legendToggle.setAttribute('aria-pressed', String(!isHidden));
  });

  document.addEventListener('click', (e) => {
    if (!legendToggle.contains(e.target) && !legendDropdown.contains(e.target)) {
      legendDropdown.classList.add('hidden');
      legendToggle.setAttribute('aria-pressed', 'false');
    }
  });

  populateLegendDropdown();
  initRouteTool();
  initLayerTool();

  window.addEventListener('resize', debounce(() => {
    if (window.trendChartInstance && state.ui.leftPaneOpen && state.data.currentTrendData) {
      renderTrendChart(state.data.currentTrendData);
    }
    if (state.data.lastRouteData && document.getElementById('tradeoff-chart')) {
      renderTradeoffChart(state.data.lastRouteData);
    }
  }, 200));
}

function buildLegendLineSvg(color, dashArray) {
  const dashAttr = dashArray ? ` stroke-dasharray="${dashArray}"` : '';
  return `<svg class="legend-line-sample" viewBox="0 0 28 10" aria-hidden="true"><line x1="1" y1="5" x2="27" y2="5" stroke="${color}" stroke-width="3" stroke-linecap="round"${dashAttr}/></svg>`;
}

function populateLegendDropdown() {
  const container = document.querySelector('.legend-dropdown-inner');
  if (!container) return;

  container.innerHTML = `
    <div class="legend-section">
      <div class="legend-title">Forest Cover</div>
      <div class="legend-items-row">
        <div class="legend-item"><span class="legend-color" style="background: #C1CEB1;"></span>Dense</div>
        <div class="legend-item"><span class="legend-color" style="background: #D4DDC7;"></span>Moderate</div>
        <div class="legend-item"><span class="legend-color" style="background: #E4EBDA;"></span>Sparse</div>
        <div class="legend-item"><span class="legend-color" style="background: #F9F8F4;"></span>Non-Forest</div>
      </div>
    </div>
    <div class="legend-section">
      <div class="legend-title">Routes &amp; Crossings</div>
      <div class="legend-items-row">
        <div class="legend-item">${buildLegendLineSvg('#ff7f00', '7,4')}<span>Fastest (Terrain Only)</span></div>
        <div class="legend-item">${buildLegendLineSvg('#377eb8', null)}<span>Balanced (Recommended)</span></div>
        <div class="legend-item">${buildLegendLineSvg('#4daf4a', '2,4')}<span>Greenest (Forest Avoidance)</span></div>
        <div class="legend-item">${buildLegendLineSvg('#d62728', '3,3')}<span>Forest-Crossing Segments</span></div>
      </div>
    </div>
  `;
}

function onZoomChange() {
  const zoom = state.map.getZoom();
  console.log(`Zoom changed to ${zoom}`);
}

function showError(message) {
  const container = document.getElementById('metrics-body') || document.getElementById('pane-content');
  const errDiv = createEl('div', 'placeholder', message);
  errDiv.style.color = '#c62828';
  container.replaceChildren(errDiv);
  document.getElementById('left-pane').classList.remove('hidden');
  state.ui.leftPaneOpen = true;
}

// ============================================
// Initialize on DOM ready
// ============================================
document.addEventListener('DOMContentLoaded', initMap);

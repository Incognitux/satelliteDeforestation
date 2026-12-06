/**
 * ForestWatch — Main Map Application
 * India forest cover map with eco-friendly route tool
 */

// ============================================
// Configuration
// ============================================
const CONFIG = {
  // India bounds: [south, west, north, east]
  indiaBounds: [[6.0, 68.0], [38.0, 98.0]],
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
    route: null,
    routeDirect: null,
    routeAlt: null,
    startMarker: null,
    endMarker: null
  },
  ui: {
    leftPaneOpen: false,
    routeToolOpen: false,
    routeMode: false, // true when placing start/end points
    placingPoint: null, // 'start' or 'end'
    selectedState: null,
    selectedDistrict: null,
    layerToolOpen: false
  },
  data: {
    states: null,
    statesPromise: null,
    districts: null,
    districtsCache: new Map(),
    loadedDistrictsState: null,
    currentTrendData: null,
    lastRouteData: null,
    lastEcoRouteCorridor: null,
    lastImpactData: null,
    lastComplianceData: null,
    lastChangeData: null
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
  metricsJob: null // current metrics job for polling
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
    maxBoundsViscosity: 1.0,
    zoomControl: true,
    attributionControl: true
  });

  // Base layer - OSM Humanitarian (HOT) style
  // Clean, minimal roads, no API key, no watermarks, works everywhere
  // Specifically designed for data overlays - highways are very subtle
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

  // Add legend
  addLegend(map);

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
// Legend
// ============================================
let legendControl = null;

function addLegend(map) {
  const legend = L.control({ position: 'bottomleft' });

  legend.onAdd = function() {
    const div = L.DomUtil.create('div', 'legend');
    div.innerHTML = `
      <div class="legend-title">Forest Cover</div>
      <div class="legend-items-row">
        <div class="legend-item"><span class="legend-color" style="background: #C1CEB1;"></span>Dense</div>
        <div class="legend-item"><span class="legend-color" style="background: #D4DDC7;"></span>Moderate</div>
        <div class="legend-item"><span class="legend-color" style="background: #E4EBDA;"></span>Sparse</div>
        <div class="legend-item"><span class="legend-color" style="background: #F9F8F4;"></span>Non-Forest</div>
      </div>
    `;
    return div;
  };

  legend.addTo(map);
  legendControl = legend;
  return legend;
}

// ============================================
// State Boundaries (GAUL Level 1)
// ============================================
async function loadStateBoundaries() {
  if (state.data.states) return state.data.states;
  if (state.data.statesPromise) return state.data.statesPromise;

  state.data.statesPromise = (async () => {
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
          // Add click handler for layer info
          layer.on('click', (e) => {
            showLayerInfo('state', feature);
            e.originalEvent.stopPropagation();
          });
        }
      }).addTo(state.map);

      state.layers.states = statesLayer;
      console.log(`Loaded ${geojson.features.length} states`);

      // Initialize search with state names
      initSearch(geojson.features.map(f => ({
        name: f.properties.ADM1_NAME || f.properties.NAME_1 || 'Unknown',
        type: 'state',
        geometry: f.geometry
      })));

      return geojson;
    } catch (error) {
      console.error('Error loading state boundaries:', error);
      // Fallback: show error in UI
      showError('Failed to load state boundaries. Please check backend.');
      return null;
    } finally {
      state.data.statesPromise = null;
    }
  })();

  return state.data.statesPromise;
}

function stateStyle(feature) {
  return {
    fillColor: '#ffffff',
    weight: 1.5,
    opacity: 0.8,
    color: '#333',
    fillOpacity: 0.1,
    dashArray: '3, 3'
  };
}

function highlightStateStyle(feature) {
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
    mouseover: function(e) {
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
    mouseout: function(e) {
      if (state.ui.selectedState !== layer) {
        layer.setStyle(stateStyle(feature));
      }
      layer.unbindTooltip();
    },
    click: function(e) {
      onStateClick(feature, layer, e);
    }
  });
}

function onStateClick(feature, layer, event) {
  // Clear previous selection
  if (state.ui.selectedState) {
    state.ui.selectedState.setStyle(stateStyle(state.ui.selectedState.feature));
  }

  // Highlight new selection
  layer.setStyle(highlightStateStyle(feature));
  state.ui.selectedState = layer;
  state.ui.selectedDistrict = null;

  // Show left pane with state metrics
  showLeftPane('state', feature);
}

// ============================================
// District Boundaries (GAUL Level 2) - loaded on state selection
// ============================================
function renderDistrictLayer(geojson, stateName) {
  state.data.districts = geojson;
  state.data.loadedDistrictsState = stateName;

  // Remove previous districts layer
  if (state.layers.districts) {
    state.map.removeLayer(state.layers.districts);
  }

  const districtsLayer = L.geoJSON(geojson, {
    style: districtStyle,
    onEachFeature: (feature, layer) => {
      onEachDistrictFeature(feature, layer);
      layer._fwInfoBound = true;
      // Add click handler for layer info
      layer.on('click', (e) => {
        showLayerInfo('district', feature);
        e.originalEvent.stopPropagation();
      });
    }
  }).addTo(state.map);

  state.layers.districts = districtsLayer;
  const districtToggle = document.getElementById('layer-districts');
  if (districtToggle) districtToggle.checked = true;

  // Update search with districts
  updateSearchWithDistricts(geojson.features);
}

async function loadDistrictBoundaries(stateName) {
  if (!stateName) return;

  // Avoid redundant layer rebuild if this state's districts are already active
  if (state.data.loadedDistrictsState === stateName && state.layers.districts) {
    if (!state.map.hasLayer(state.layers.districts)) {
      state.layers.districts.addTo(state.map);
    }
    const districtToggle = document.getElementById('layer-districts');
    if (districtToggle) districtToggle.checked = true;
    return;
  }

  // Abort any in-flight districts fetch for a previously clicked state
  if (state.controllers.districts) {
    state.controllers.districts.abort();
  }

  // Serve from in-memory cache if previously fetched
  if (state.data.districtsCache.has(stateName)) {
    const cachedGeojson = state.data.districtsCache.get(stateName);
    renderDistrictLayer(cachedGeojson, stateName);
    return;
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

    state.data.districtsCache.set(stateName, geojson);
    renderDistrictLayer(geojson, stateName);
    console.log(`Loaded ${geojson.features.length} districts for ${stateName}`);
  } catch (error) {
    if (error.name === 'AbortError') return;
    console.error('Error loading district boundaries:', error);
  } finally {
    if (state.controllers.districts === controller) {
      state.controllers.districts = null;
    }
  }
}

function districtStyle(feature) {
  return {
    fillColor: '#e8f5e9',
    weight: 1,
    opacity: 0.6,
    color: '#2d6a4f',
    fillOpacity: 0.2
  };
}

function highlightDistrictStyle(feature) {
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
    mouseover: function(e) {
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
    mouseout: function(e) {
      if (state.ui.selectedDistrict !== layer) {
        layer.setStyle(districtStyle(feature));
      }
      layer.unbindTooltip();
    },
    click: function(e) {
      onDistrictClick(feature, layer, e);
    }
  });
}

function onDistrictClick(feature, layer, event) {
  // Clear previous district selection
  if (state.ui.selectedDistrict) {
    state.ui.selectedDistrict.setStyle(districtStyle(state.ui.selectedDistrict.feature));
  }

  // Highlight new selection
  layer.setStyle(highlightDistrictStyle(feature));
  state.ui.selectedDistrict = layer;

  // Show left pane with district metrics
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

  // Abort any in-flight metrics, trend, or change requests from prior selections
  if (state.controllers.metrics) {
    state.controllers.metrics.abort();
  }
  if (state.controllers.trend) {
    state.controllers.trend.abort();
  }
  if (state.controllers.change) {
    state.controllers.change.abort();
    state.controllers.change = null;
  }

  const controller = new AbortController();
  state.controllers.metrics = controller;
  const requestId = ++state.metricsRequestId;
  state.changeRequestId++;

  // Update title
  const name = feature.properties.ADM1_NAME || feature.properties.ADM2_NAME ||
               feature.properties.NAME_1 || feature.properties.NAME_2 || 'Unknown';
  title.textContent = `${name} — Forest Metrics`;

  // Show loading with progress indicator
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

  // Load districts in background (non-blocking) immediately when a state is clicked
  if (type === 'state') {
    loadDistrictBoundaries(name);
  }

  // Start async metrics job (with region info for cache lookup)
  try {
    const geometry = feature.geometry;
    const regionType = type === 'state' ? 'state' : 'district';
    const stateName = type === 'district' ? state.ui.selectedState?.feature?.properties?.ADM1_NAME : null;

    const response = await fetch(`${CONFIG.apiBase}/metrics`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      signal: controller.signal,
      body: JSON.stringify({
        geometry: geometry,
        year_start: 2015,
        year_end: 2024,
        region_type: regionType,
        region_name: name,
        state_name: stateName
      })
    });
    if (!response.ok) throw new Error('Failed to start metrics computation');

    const jobData = await response.json();
    if (controller.signal.aborted || requestId !== state.metricsRequestId) return;

    // If cached, jobData will have the metrics directly (no job_id)
    if (jobData.fromCache) {
      renderMetrics(content, jobData, name);
    } else {
      state.metricsJob = jobData.job_id;
      // Poll for results
      await pollMetricsJob(jobData.job_id, content, name, controller.signal, requestId);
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

async function pollMetricsJob(jobId, content, regionName, signal, requestId) {
  const maxAttempts = 180; // 90 seconds max (500ms intervals)
  let attempts = 0;

  while (attempts < maxAttempts) {
    if (signal?.aborted || requestId !== state.metricsRequestId) return;
    await sleepWithSignal(500, signal);
    if (signal?.aborted || requestId !== state.metricsRequestId) return;
    attempts++;

    try {
      const response = await fetch(`${CONFIG.apiBase}/metrics/status/${encodeURIComponent(jobId)}`, {
        signal
      });
      if (!response.ok) continue;

      const job = await response.json();
      if (signal?.aborted || requestId !== state.metricsRequestId) return;

      if (job.status === 'completed') {
        renderMetrics(content, job.result, regionName);
        return;
      } else if (job.status === 'failed') {
        const errMsg = escapeHtml(job.error || 'Unknown error');
        content.innerHTML = `<div class="placeholder" style="color: #c62828;">Failed: ${errMsg}</div>`;
        return;
      }
      // Still pending - update progress indicator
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

  if (!signal?.aborted && requestId === state.metricsRequestId) {
    content.innerHTML = '<div class="placeholder" style="color: #c62828;">Request timed out. Please try again.</div>';
  }
}

function renderMetrics(container, metrics, regionName) {
  const {
    forestAreaHa,
    forestCoverPct,
    annualLossHa,
    trendData
  } = metrics || {};

  state.data.currentTrendData = trendData;
  if (state.ui.selectedDistrict?.feature?.properties &&
      forestAreaHa !== null && forestAreaHa !== undefined && Number.isFinite(Number(forestAreaHa))) {
    state.ui.selectedDistrict.feature.properties.forestAreaHa = Number(forestAreaHa);
  }
  const netChangeVal = typeof metrics?.netChangeHa === 'number' ? metrics.netChangeHa : Number(metrics?.netChangeHa);
  const netChangeColor = Number.isFinite(netChangeVal) && netChangeVal < 0 ? '#c62828' : '#2d6a4f';

  const html = `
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
        <div class="metric-label">Net Change (2015-2024)</div>
        <div class="metric-value" style="color: ${netChangeColor}">
          ${formatNumber(metrics?.netChangeHa)}<span class="metric-unit">ha</span>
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

  container.innerHTML = html;

  // Render chart
  renderTrendChart(trendData);

  // Add event listener for period change
  document.getElementById('trend-period').addEventListener('change', async (e) => {
    const years = parseInt(e.target.value, 10);
    const yearEnd = 2024;
    const yearStart = yearEnd - years + 1;

    if (state.controllers.trend) {
      state.controllers.trend.abort();
    }
    const controller = new AbortController();
    state.controllers.trend = controller;
    const trendRequestId = ++state.trendRequestId;

    try {
      const isDistrict = !!state.ui.selectedDistrict;
      const isState = !isDistrict && !!state.ui.selectedState;
      const geometry = isState ? state.ui.selectedState?.feature?.geometry :
                                 state.ui.selectedDistrict?.feature?.geometry;
      const name = isState ? (state.ui.selectedState?.feature?.properties?.ADM1_NAME || state.ui.selectedState?.feature?.properties?.NAME_1) :
                           (state.ui.selectedDistrict?.feature?.properties?.ADM2_NAME || state.ui.selectedDistrict?.feature?.properties?.NAME_2);
      const regionType = isState ? 'state' : 'district';
      const stateName = isState ? null : state.ui.selectedState?.feature?.properties?.ADM1_NAME;

      // Show loading in chart area
      const canvas = document.getElementById('trend-chart');
      if (canvas) {
        const context = canvas.getContext('2d');
        context.fillStyle = '#999';
        context.font = '14px sans-serif';
        context.textAlign = 'center';
        context.fillText('Loading...', canvas.width / 2 / window.devicePixelRatio, canvas.height / 2 / window.devicePixelRatio);
      }

      const response = await fetch(`${CONFIG.apiBase}/metrics`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        body: JSON.stringify({
          geometry: geometry,
          year_start: yearStart,
          year_end: yearEnd,
          region_type: regionType,
          region_name: name,
          state_name: stateName
        })
      });
      if (!response.ok) throw new Error('Failed to start metrics computation');

      const jobData = await response.json();
      if (controller.signal.aborted || trendRequestId !== state.trendRequestId) return;

      // If cached, use directly; else poll
      if (jobData.fromCache) {
        state.data.currentTrendData = jobData.trendData;
        renderTrendChart(jobData.trendData);
      } else {
        const result = await pollMetricsJobSimple(jobData.job_id, controller.signal, trendRequestId);
        if (result && !controller.signal.aborted && trendRequestId === state.trendRequestId) {
          state.data.currentTrendData = result.trendData;
          renderTrendChart(result.trendData);
        }
      }
    } catch (error) {
      if (error.name === 'AbortError') return;
      console.error('Error updating trend:', error);
    } finally {
      if (state.controllers.trend === controller) {
        state.controllers.trend = null;
      }
    }
  });
}

async function pollMetricsJobSimple(jobId, signal, trendRequestId) {
  const maxAttempts = 180; // 90 seconds max
  let attempts = 0;

  while (attempts < maxAttempts) {
    if (signal?.aborted || trendRequestId !== state.trendRequestId) return null;
    await sleepWithSignal(500, signal);
    if (signal?.aborted || trendRequestId !== state.trendRequestId) return null;
    attempts++;

    try {
      const response = await fetch(`${CONFIG.apiBase}/metrics/status/${encodeURIComponent(jobId)}`, {
        signal
      });
      if (!response.ok) continue;

      const job = await response.json();
      if (signal?.aborted || trendRequestId !== state.trendRequestId) return null;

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

  // Destroy existing chart if any
  if (window.trendChartInstance) {
    window.trendChartInstance.destroy();
  }

  // Simple chart using Canvas API (no external library)
  const canvas = ctx;
  const context = canvas.getContext('2d');
  const width = canvas.parentElement.clientWidth;
  const height = 250;
  canvas.width = width * window.devicePixelRatio;
  canvas.height = height * window.devicePixelRatio;
  context.scale(window.devicePixelRatio, window.devicePixelRatio);
  canvas.style.width = width + 'px';
  canvas.style.height = height + 'px';

  if (!trendData || trendData.length === 0) {
    // Draw placeholder
    context.fillStyle = '#999';
    context.font = '14px sans-serif';
    context.textAlign = 'center';
    context.fillText('No trend data available', width / 2, height / 2);
    return;
  }

  // Extract years and values
  const years = trendData.map(d => d.year);
  const values = trendData.map(d => d.forestAreaHa);

  const minVal = Math.min(...values);
  const maxVal = Math.max(...values);
  const range = maxVal - minVal || 1;

  const padding = { top: 20, right: 10, bottom: 40, left: 60 };
  const chartWidth = width - padding.left - padding.right;
  const chartHeight = height - padding.top - padding.bottom;

  // Draw axes
  context.strokeStyle = '#ddd';
  context.lineWidth = 1;

  // Y axis
  context.beginPath();
  context.moveTo(padding.left, padding.top);
  context.lineTo(padding.left, padding.top + chartHeight);
  context.stroke();

  // X axis
  context.beginPath();
  context.moveTo(padding.left, padding.top + chartHeight);
  context.lineTo(padding.left + chartWidth, padding.top + chartHeight);
  context.stroke();

  // Y labels (5 ticks)
  context.fillStyle = '#666';
  context.font = '11px sans-serif';
  context.textAlign = 'right';
  context.textBaseline = 'middle';
  for (let i = 0; i <= 4; i++) {
    const val = minVal + (range * i / 4);
    const y = padding.top + chartHeight - (chartHeight * i / 4);
    context.fillText((val / 1000).toFixed(0) + 'k', padding.left - 8, y);
  }

  // X labels (years)
  context.textAlign = 'center';
  context.textBaseline = 'top';
  years.forEach((year, i) => {
    const x = padding.left + (chartWidth * i / (years.length - 1 || 1));
    context.fillText(year.toString(), x, padding.top + chartHeight + 4);
  });

  // Draw line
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

  // Draw points
  context.fillStyle = '#2d6a4f';
  values.forEach((val, i) => {
    const x = padding.left + (chartWidth * i / (values.length - 1 || 1));
    const y = padding.top + chartHeight - (chartHeight * (val - minVal) / range);
    context.beginPath();
    context.arc(x, y, 4, 0, Math.PI * 2);
    context.fill();
  });

  // Y axis label
  context.save();
  context.translate(15, height / 2);
  context.rotate(-Math.PI / 2);
  context.fillStyle = '#666';
  context.font = '11px sans-serif';
  context.textAlign = 'center';
  context.fillText('Forest Area (ha)', 0, 0);
  context.restore();

  window.trendChartInstance = { destroy: () => {} }; // placeholder
}

// ============================================
// Search Functionality
// ============================================
function initSearch(stateItems) {
  const input = document.getElementById('search-input');
  const results = document.getElementById('search-results');

  state.searchItems = stateItems;

  const stateIcon = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2v20M12 2l-6 6h12l-6 6"/></svg>`;
  const districtIcon = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/></svg>`;

  const renderSearchMatches = debounce((rawValue) => {
    const query = rawValue.toLowerCase().trim();
    if (query.length < 1) {
      results.replaceChildren();
      results.classList.add('hidden');
      return;
    }

    const matches = (state.searchItems || [])
      .filter(item => item.name && item.name.toLowerCase().includes(query))
      .slice(0, 10);

    if (matches.length === 0) {
      results.replaceChildren();
      results.classList.add('hidden');
      return;
    }

    const fragment = document.createDocumentFragment();
    matches.forEach(item => {
      const el = document.createElement('div');
      el.className = 'search-result-item';
      el.dataset.type = item.type;
      el.dataset.name = item.name;

      const iconSpan = document.createElement('span');
      iconSpan.className = 'result-icon';
      iconSpan.innerHTML = item.type === 'state' ? stateIcon : districtIcon;

      const infoDiv = document.createElement('div');
      infoDiv.className = 'result-info';

      const nameDiv = document.createElement('div');
      nameDiv.className = 'result-name';
      nameDiv.textContent = item.name;

      const typeDiv = document.createElement('div');
      typeDiv.className = 'result-type';
      typeDiv.textContent = item.type;

      infoDiv.append(nameDiv, typeDiv);
      el.append(iconSpan, infoDiv);
      el.addEventListener('click', () => {
        selectSearchResult(item.name, item.type);
      });
      fragment.appendChild(el);
    });

    results.replaceChildren(fragment);
    results.classList.remove('hidden');
  }, 150);

  input.addEventListener('input', (e) => {
    if (e.target.value.trim().length < 1) {
      results.replaceChildren();
      results.classList.add('hidden');
      return;
    }
    renderSearchMatches(e.target.value);
  });

  // Close results on click outside
  document.addEventListener('click', (e) => {
    if (!e.target.closest('.search-container')) {
      results.classList.add('hidden');
    }
  });
}

function updateSearchWithDistricts(districtFeatures) {
  const districtItems = districtFeatures.map(f => ({
    name: f.properties.ADM2_NAME || f.properties.NAME_2 || 'Unknown',
    type: 'district',
    geometry: f.geometry
  }));
  state.searchItems = [...(state.searchItems || []).filter(i => i.type === 'state'), ...districtItems];
}

function selectSearchResult(name, type) {
  const results = document.getElementById('search-results');
  const input = document.getElementById('search-input');

  results.classList.add('hidden');
  input.value = '';

  if (type === 'state') {
    // Find and click the state layer
    if (state.layers.states) {
      state.layers.states.eachLayer(layer => {
        const layerName = layer.feature.properties.ADM1_NAME || layer.feature.properties.NAME_1;
        if (layerName === name) {
          onStateClick(layer.feature, layer, { originalEvent: new Event('click') });
        }
      });
    }
  } else if (type === 'district') {
    // Find and click the district layer
    if (state.layers.districts) {
      state.layers.districts.eachLayer(layer => {
        const layerName = layer.feature.properties.ADM2_NAME || layer.feature.properties.NAME_2;
        if (layerName === name) {
          onDistrictClick(layer.feature, layer, { originalEvent: new Event('click') });
        }
      });
    }
  }
}

// ============================================
// Route Tool (Eco-Friendly Route)
// ============================================
function setRightDrawer(drawer) {
  const routeTool = document.getElementById('route-tool');
  const layerTool = document.getElementById('layer-tool');
  const routeToggleBtn = document.getElementById('toggle-route');
  const layerToggleBtn = document.getElementById('toggle-layers');

  const openRoute = drawer === 'route';
  const openLayers = drawer === 'layers';

  state.ui.routeToolOpen = openRoute;
  state.ui.layerToolOpen = openLayers;

  if (routeTool) routeTool.classList.toggle('hidden', !openRoute);
  if (layerTool) layerTool.classList.toggle('hidden', !openLayers);

  if (routeToggleBtn) routeToggleBtn.setAttribute('aria-expanded', String(openRoute));
  if (layerToggleBtn) layerToggleBtn.setAttribute('aria-expanded', String(openLayers));

  if (!openRoute && state.ui.routeMode) {
    exitRouteMode();
  }
}

function initRouteTool() {
  const toggleBtn = document.getElementById('toggle-route');
  const closeBtn = document.getElementById('close-route');
  const startInput = document.getElementById('start-point');
  const endInput = document.getElementById('end-point');
  const generateBtn = document.getElementById('generate-route');
  const clearBtn = document.getElementById('clear-route');
  const assessBtn = document.getElementById('assess-impact-compliance-btn');
  const corridorChangeBtn = document.getElementById('detect-corridor-clearings-btn');
  const boundaryInput = document.getElementById('approved-boundary-input');
  const boundaryFileInput = document.getElementById('approved-boundary-file');

  toggleBtn.addEventListener('click', () => {
    setRightDrawer(state.ui.routeToolOpen ? null : 'route');
  });

  closeBtn.addEventListener('click', () => {
    abortRouteAnalysisControllers();
    setRightDrawer(null);
  });

  startInput.addEventListener('click', () => enterRouteMode('start'));
  endInput.addEventListener('click', () => enterRouteMode('end'));

  generateBtn.addEventListener('click', generateRoute);
  clearBtn.addEventListener('click', clearRoute);

  if (assessBtn) {
    assessBtn.addEventListener('click', runImpactAndCompliance);
  }
  if (corridorChangeBtn) {
    corridorChangeBtn.addEventListener('click', runCorridorChangeDetection);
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
      try {
        const text = await file.text();
        if (boundaryInput) boundaryInput.value = text;
        if (filenameEl) filenameEl.textContent = file.name;
        if (errEl) {
          errEl.textContent = '';
          errEl.classList.add('hidden');
        }
      } catch (err) {
        if (errEl) {
          errEl.textContent = 'Failed to read boundary file.';
          errEl.classList.remove('hidden');
        }
      }
    });
  }
}

function abortRouteAnalysisControllers() {
  if (state.controllers.route) {
    state.controllers.route.abort();
    state.controllers.route = null;
  }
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
}

function enterRouteMode(pointType) {
  state.ui.routeMode = true;
  state.ui.placingPoint = pointType;

  const startInput = document.getElementById('start-point');
  const endInput = document.getElementById('end-point');
  const generateBtn = document.getElementById('generate-route');

  startInput.style.background = pointType === 'start' ? '#e8f5e9' : '#f8f9fa';
  endInput.style.background = pointType === 'end' ? '#e8f5e9' : '#f8f9fa';

  // Update map cursor
  state.map.getContainer().style.cursor = 'crosshair';
}

function exitRouteMode() {
  state.ui.routeMode = false;
  state.ui.placingPoint = null;

  const startInput = document.getElementById('start-point');
  const endInput = document.getElementById('end-point');

  startInput.style.background = '#f8f9fa';
  endInput.style.background = '#f8f9fa';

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

  exitRouteMode();
  updateGenerateButton();
}

function setStartPoint(lat, lng, coordStr) {
  const input = document.getElementById('start-point');
  input.value = coordStr;
  input.dataset.lat = lat;
  input.dataset.lng = lng;

  // Add/update marker
  if (state.layers.startMarker) {
    state.map.removeLayer(state.layers.startMarker);
  }
  state.layers.startMarker = L.marker([lat, lng], {
    icon: L.divIcon({
      className: 'route-marker start',
      html: '<div style="width: 24px; height: 24px; background: #2d6a4f; border: 3px solid white; border-radius: 50%; box-shadow: 0 2px 6px rgba(0,0,0,0.3);"></div>',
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

  // Add/update marker
  if (state.layers.endMarker) {
    state.map.removeLayer(state.layers.endMarker);
  }
  state.layers.endMarker = L.marker([lat, lng], {
    icon: L.divIcon({
      className: 'route-marker end',
      html: '<div style="width: 24px; height: 24px; background: #c62828; border: 3px solid white; border-radius: 50%; box-shadow: 0 2px 6px rgba(0,0,0,0.3);"></div>',
      iconSize: [24, 24],
      iconAnchor: [12, 12]
    })
  }).addTo(state.map);
}

function updateGenerateButton() {
  const generateBtn = document.getElementById('generate-route');
  const clearBtn = document.getElementById('clear-route');
  const hasStart = document.getElementById('start-point').dataset.lat;
  const hasEnd = document.getElementById('end-point').dataset.lat;

  generateBtn.disabled = !(hasStart && hasEnd);
  clearBtn.disabled = !(hasStart || hasEnd);
}

async function generateRoute(e) {
  if (e && typeof e.preventDefault === 'function') e.preventDefault();

  const startInput = document.getElementById('start-point');
  const endInput = document.getElementById('end-point');
  const infraSelect = document.getElementById('infrastructure-type');
  const generateBtn = document.getElementById('generate-route');
  const resultsDiv = document.getElementById('route-results');

  const startLat = parseFloat(startInput.dataset.lat);
  const startLng = parseFloat(startInput.dataset.lng);
  const endLat = parseFloat(endInput.dataset.lat);
  const endLng = parseFloat(endInput.dataset.lng);

  if (!Number.isFinite(startLat) || !Number.isFinite(startLng) ||
      !Number.isFinite(endLat) || !Number.isFinite(endLng)) return;

  abortRouteAnalysisControllers();
  resetAssessmentPanels();
  state.data.lastRouteData = null;
  state.data.lastEcoRouteCorridor = null;

  const controller = new AbortController();
  state.controllers.route = controller;

  generateBtn.disabled = true;
  generateBtn.textContent = 'Generating...';
  resultsDiv.classList.add('hidden');

  try {
    const response = await fetch(`${CONFIG.apiBase}/route`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      signal: controller.signal,
      body: JSON.stringify({
        start: [startLng, startLat], // GeoJSON: [lon, lat]
        end: [endLng, endLat],
        infrastructure_type: infraSelect.value
      })
    });

    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.detail || 'Failed to generate route');
    }

    const data = await response.json();
    if (controller.signal.aborted) return;

    state.data.lastRouteData = data;
    state.data.lastEcoRouteCorridor =
      data.corridorGeometry ||
      data.aoiGeometry ||
      buildRouteAoiGeometry(data, [startLng, startLat], [endLng, endLat], getSelectedBufferWidthM());

    // Render eco route, direct route, and alternative routes (C4)
    renderRoute(data.ecoRoute, 'eco');
    renderRoute(data.directRoute, 'direct');
    renderAlternativeRoutes(data.alternativeRoutes);
    fitActiveRouteBounds();

    // Show comparison
    showRouteComparison(data.comparison, data.alternativeRoutes);

    // Reveal C1–C3 Impact & Compliance review controls
    const assessmentPanel = document.getElementById('route-assessment-panel');
    if (assessmentPanel && data.ecoRoute?.geometry) {
      assessmentPanel.classList.remove('hidden');
    }

  } catch (error) {
    if (error.name === 'AbortError') return;
    console.error('Route generation error:', error);
    alert(`Failed to generate route: ${error.message}`);
  } finally {
    if (state.controllers.route === controller) {
      state.controllers.route = null;
    }
    generateBtn.disabled = !(startInput.dataset.lat && endInput.dataset.lat);
    generateBtn.textContent = 'Generate Route';
  }
}

function fitActiveRouteBounds() {
  const activeLayers = [state.layers.route, state.layers.routeDirect, state.layers.routeAlt].filter(Boolean);
  if (activeLayers.length === 0) return;
  const bounds = L.featureGroup(activeLayers).getBounds();
  if (bounds && typeof bounds.isValid === 'function' ? bounds.isValid() : true) {
    state.map.fitBounds(bounds, { padding: [50, 50], maxZoom: 12 });
  }
}

function renderRoute(routeData, type) {
  // Remove existing route layer of this type
  const layerKey = type === 'eco' ? 'route' : 'routeDirect';
  if (state.layers[layerKey]) {
    state.map.removeLayer(state.layers[layerKey]);
    state.layers[layerKey] = null;
  }

  if (!routeData || !routeData.geometry) return;

  const color = type === 'eco' ? '#2d6a4f' : '#6c757d';
  const dashArray = type === 'eco' ? null : '8, 8';

  const routeLayer = L.geoJSON(routeData.geometry, {
    style: {
      color: color,
      weight: 3,
      opacity: 0.9,
      dashArray: dashArray,
      lineCap: 'round',
      lineJoin: 'round'
    },
    onEachFeature: (feature, layer) => {
      // Add type property for identification
      feature.properties = feature.properties || {};
      feature.properties.type = type;
      layer._fwInfoBound = true;
      // Click handler for layer info
      layer.on('click', (e) => {
        showLayerInfo('route', feature);
        e.originalEvent?.stopPropagation?.();
      });
    }
  }).addTo(state.map);

  state.layers[layerKey] = routeLayer;

  // Show route layers group in layer control
  const routeLayersGroup = document.getElementById('route-layers-group');
  if (routeLayersGroup) {
    routeLayersGroup.hidden = false;
    routeLayersGroup.style.display = 'block';
  }
  if (type === 'eco') {
    const ecoToggle = document.getElementById('layer-eco-route');
    if (ecoToggle) ecoToggle.checked = true;
  } else {
    const directToggle = document.getElementById('layer-direct-route');
    if (directToggle) directToggle.checked = true;
  }
}

function renderAlternativeRoutes(alternativeRoutes) {
  if (state.layers.routeAlt) {
    state.map.removeLayer(state.layers.routeAlt);
    state.layers.routeAlt = null;
  }

  const altRow = document.getElementById('layer-alt-route-row');
  const altToggle = document.getElementById('layer-alt-route');

  const validAlts = Array.isArray(alternativeRoutes)
    ? alternativeRoutes.filter((alt) => alt && alt.geometry)
    : [];

  if (validAlts.length === 0) {
    if (altRow) altRow.hidden = true;
    if (altToggle) altToggle.checked = false;
    return;
  }

  const altColors = ['#0d9488', '#d97706'];
  const group = L.featureGroup();

  validAlts.forEach((alt, idx) => {
    const color = altColors[idx % altColors.length];
    const altSubLayer = L.geoJSON(alt.geometry, {
      style: {
        color: color,
        weight: 3,
        opacity: 0.85,
        dashArray: '6, 6',
        lineCap: 'round',
        lineJoin: 'round'
      },
      onEachFeature: (feature, layer) => {
        feature.properties = {
          ...(feature.properties || {}),
          type: 'alt',
          altIndex: idx,
          distanceKm: alt.distanceKm,
          forestCrossedHa: alt.forestCrossedHa,
          impactScore: alt.impactScore,
          corridorOverlapPct: alt.corridorOverlapPct
        };
        layer._fwInfoBound = true;
        layer.on('click', (e) => {
          showLayerInfo('route', feature);
          e.originalEvent?.stopPropagation?.();
        });
      }
    });
    altSubLayer.addTo(group);
  });

  group.addTo(state.map);
  state.layers.routeAlt = group;

  const routeLayersGroup = document.getElementById('route-layers-group');
  if (routeLayersGroup) {
    routeLayersGroup.hidden = false;
    routeLayersGroup.style.display = 'block';
  }
  if (altRow) altRow.hidden = false;
  if (altToggle) altToggle.checked = true;
}

function showRouteComparison(comparison, alternativeRoutes = []) {
  const resultsDiv = document.getElementById('route-results');

  if (!comparison) {
    resultsDiv.classList.add('hidden');
    return;
  }

  const { eco = {}, direct = {} } = comparison;

  const ecoIcon = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2v20M12 2l-6 6h12l-6 6"/></svg>`;
  const directIcon = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M12 5v14"/></svg>`;
  const altIcon = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="16 3 21 3 21 8"/><line x1="4" y1="20" x2="21" y2="3"/></svg>`;

  const ecoImpact = escapeHtml(eco.impactScore ?? '—');
  const directImpact = escapeHtml(direct.impactScore ?? '—');

  const altCardsHtml = (Array.isArray(alternativeRoutes) ? alternativeRoutes : [])
    .filter((alt) => alt && typeof alt === 'object')
    .map((alt, idx) => {
      const label = alternativeRoutes.length > 1 ? `Alternative Route ${idx + 1}` : 'Alternative Route';
      const altImpact = Number.isFinite(Number(alt.impactScore))
        ? formatNumber(alt.impactScore, 3)
        : escapeHtml(alt.impactScore ?? '—');
      return `
      <div class="route-option alt" data-alt-index="${idx}">
        <h4>${altIcon}<span>${escapeHtml(label)}</span></h4>
        <div class="route-metrics route-metrics-alt">
          <div class="route-metric"><span class="label">Distance</span><span class="value">${formatNumber(alt.distanceKm, 1)} km</span></div>
          <div class="route-metric"><span class="label">Forest Crossed</span><span class="value">${formatNumber(alt.forestCrossedHa)} ha</span></div>
          <div class="route-metric"><span class="label">Est. Impact</span><span class="value">${altImpact}</span></div>
          <div class="route-metric"><span class="label">Overlap</span><span class="value">${formatNumber(alt.corridorOverlapPct, 1)}%</span></div>
        </div>
      </div>`;
    })
    .join('');

  resultsDiv.innerHTML = `
    <div class="route-comparison-title">Route Comparison</div>
    <div class="route-comparison">
      <div class="route-option eco">
        <h4>${ecoIcon}<span>Eco-Friendly Route</span></h4>
        <div class="route-metrics">
          <div class="route-metric"><span class="label">Distance</span><span class="value">${formatNumber(eco.distanceKm, 1)} km</span></div>
          <div class="route-metric"><span class="label">Forest Crossed</span><span class="value">${formatNumber(eco.forestCrossedHa)} ha</span></div>
          <div class="route-metric"><span class="label">Est. Impact</span><span class="value">${ecoImpact}</span></div>
        </div>
      </div>
      <div class="route-option direct">
        <h4>${directIcon}<span>Direct Route</span></h4>
        <div class="route-metrics">
          <div class="route-metric"><span class="label">Distance</span><span class="value">${formatNumber(direct.distanceKm, 1)} km</span></div>
          <div class="route-metric"><span class="label">Forest Crossed</span><span class="value">${formatNumber(direct.forestCrossedHa)} ha</span></div>
          <div class="route-metric"><span class="label">Est. Impact</span><span class="value">${directImpact}</span></div>
        </div>
      </div>
      ${altCardsHtml}
    </div>
    <div class="route-savings">
      <strong>Savings:</strong> ${formatNumber(comparison.savings?.forestHa)} ha less forest crossed
      (${formatNumber(comparison.savings?.percentReduction, 1)}% reduction)
    </div>
  `;

  resultsDiv.classList.remove('hidden');
}

function resetAssessmentPanels() {
  const assessmentPanel = document.getElementById('route-assessment-panel');
  const impactResults = document.getElementById('impact-results');
  const complianceResults = document.getElementById('compliance-results');
  const routeChangeResults = document.getElementById('route-change-results');
  const boundaryError = document.getElementById('boundary-error');

  if (assessmentPanel) assessmentPanel.classList.add('hidden');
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
  if (boundaryError) {
    boundaryError.textContent = '';
    boundaryError.classList.add('hidden');
  }
  state.data.lastImpactData = null;
  state.data.lastComplianceData = null;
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

function buildRouteAoiGeometry(routeData, startLonLat, endLonLat, bufferWidthM = 1000) {
  const pts = [];
  const ecoCoords = extractLineCoordinates(routeData?.ecoRoute?.geometry);
  ecoCoords.forEach((c) => {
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

function parseOptionalApprovedBoundary() {
  const input = document.getElementById('approved-boundary-input');
  const raw = input ? input.value.trim() : '';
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
    if (!parsed.geometry || !['Polygon', 'MultiPolygon'].includes(parsed.geometry.type)) {
      return { valid: false, error: 'Feature must contain a Polygon or MultiPolygon geometry.' };
    }
    return { valid: true, geometry: parsed.geometry };
  }

  if (parsed.type === 'FeatureCollection') {
    const first = Array.isArray(parsed.features) ? parsed.features[0] : null;
    if (!first?.geometry || !['Polygon', 'MultiPolygon'].includes(first.geometry.type)) {
      return { valid: false, error: 'FeatureCollection must contain a Polygon or MultiPolygon feature.' };
    }
    return { valid: true, geometry: first.geometry };
  }

  return { valid: false, error: 'Unsupported GeoJSON type. Use Polygon, MultiPolygon, Feature, or FeatureCollection.' };
}

async function runImpactAndCompliance() {
  const ecoRoute = state.data.lastRouteData?.ecoRoute;
  if (!ecoRoute || !ecoRoute.geometry) return;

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
    buildRouteAoiGeometry(state.data.lastRouteData, null, null, corridorWidthM);
  const routeCoords = extractLineCoordinates(ecoRoute.geometry);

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
      aoi_geometry: aoiGeometry,
      route_coords: routeCoords,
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
      alignment_or_aoi: ecoRoute.geometry,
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

  if (assessBtn) {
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

  const grid = createEl('div', 'assessment-grid');
  grid.append(
    createMetricNode('Outside Boundary', `${formatNumber(data?.outsideBoundaryHa)} ha`),
    createMetricNode('Outside Share', `${formatNumber(data?.outsidePct, 1)}%`)
  );

  const disclaimerText =
    data?.disclaimer ||
    'Compliance indicators represent satellite-derived evidence for review, not legal findings.';
  const disclaimerEl = createEl('div', 'assessment-disclaimer', disclaimerText);

  card.append(header, sourceRow, grid, disclaimerEl);
  container.replaceChildren(card);
  container.classList.remove('hidden');
}

function getSelectedRegionGeometry() {
  return (
    state.ui.selectedDistrict?.feature?.geometry ||
    state.ui.selectedState?.feature?.geometry ||
    null
  );
}

async function runRegionChangeDetection() {
  const geometry = getSelectedRegionGeometry() || state.data.lastEcoRouteCorridor;
  const yearBeforeInput = document.getElementById('change-year-before');
  const yearAfterInput = document.getElementById('change-year-after');
  const btn = document.getElementById('detect-clearings-btn');
  const errorEl = document.getElementById('change-error');
  const resultsEl = document.getElementById('change-results');

  const yearBefore = parseInt(yearBeforeInput?.value || '2019', 10);
  const yearAfter = parseInt(yearAfterInput?.value || '2024', 10);

  await executeChangeDetection({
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
  const geometry =
    state.data.lastEcoRouteCorridor ||
    buildRouteAoiGeometry(state.data.lastRouteData, null, null, getSelectedBufferWidthM());
  const btn = document.getElementById('detect-corridor-clearings-btn');
  const resultsEl = document.getElementById('route-change-results');

  await executeChangeDetection({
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
  geometry,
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

  if (!geometry) {
    const msg = 'Select a state, district, or generate a route first.';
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

  try {
    const response = await fetch(`${CONFIG.apiBase}/change`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      signal: controller.signal,
      body: JSON.stringify({
        geometry,
        year_before: yearBefore,
        year_after: yearAfter
      })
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
    if (buttonEl) {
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
    createMetricNode('Clearing Patches', formatNumber(data?.patchCount))
  );

  card.append(header, grid);
  container.replaceChildren(card);
  container.classList.remove('hidden');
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
      const isLinear = Boolean(feature?.properties?.isLinear || feature?.properties?.type === 'linear');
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
  state.data.lastRouteData = null;
  state.data.lastEcoRouteCorridor = null;

  // Remove markers
  if (state.layers.startMarker) {
    state.map.removeLayer(state.layers.startMarker);
    state.layers.startMarker = null;
  }
  if (state.layers.endMarker) {
    state.map.removeLayer(state.layers.endMarker);
    state.layers.endMarker = null;
  }

  // Remove route layers
  if (state.layers.route) {
    state.map.removeLayer(state.layers.route);
    state.layers.route = null;
  }
  if (state.layers.routeDirect) {
    state.map.removeLayer(state.layers.routeDirect);
    state.layers.routeDirect = null;
  }
  if (state.layers.routeAlt) {
    state.map.removeLayer(state.layers.routeAlt);
    state.layers.routeAlt = null;
  }

  // Reset inputs
  document.getElementById('start-point').value = '';
  document.getElementById('start-point').removeAttribute('data-lat');
  document.getElementById('start-point').removeAttribute('data-lng');
  document.getElementById('end-point').value = '';
  document.getElementById('end-point').removeAttribute('data-lat');
  document.getElementById('end-point').removeAttribute('data-lng');

  // Reset buttons
  document.getElementById('generate-route').disabled = true;
  document.getElementById('clear-route').disabled = true;

  // Hide results
  document.getElementById('route-results').classList.add('hidden');

  // Hide route layers group in layer control
  const routeLayersGroup = document.getElementById('route-layers-group');
  if (routeLayersGroup) {
    routeLayersGroup.hidden = true;
    routeLayersGroup.style.display = 'none';
  }
  const altRow = document.getElementById('layer-alt-route-row');
  if (altRow) altRow.hidden = true;
  document.getElementById('layer-eco-route').checked = false;
  document.getElementById('layer-direct-route').checked = false;
  const altToggle = document.getElementById('layer-alt-route');
  if (altToggle) altToggle.checked = false;
}

// ============================================
// Layer Control (F1: Interactive Report View)
// ============================================
function initLayerTool() {
  const toggleBtn = document.getElementById('toggle-layers');
  const closeBtn = document.getElementById('close-layers');
  const legendBtn = document.getElementById('toggle-legend');

  toggleBtn.addEventListener('click', () => {
    setRightDrawer(state.ui.layerToolOpen ? null : 'layers');
  });

  closeBtn.addEventListener('click', () => {
    setRightDrawer(null);
  });

  // Legend toggle
  legendBtn.addEventListener('click', () => {
    const legend = document.querySelector('.leaflet-control-container .legend');
    if (legend) {
      const isHidden = legend.classList.toggle('hidden');
      legendBtn.setAttribute('aria-pressed', !isHidden);
    }
  });

  // Base layer toggle
  document.getElementById('layer-base').addEventListener('change', (e) => {
    if (e.target.checked) {
      state.layers.base.addTo(state.map);
    } else {
      state.map.removeLayer(state.layers.base);
    }
  });

  // Forest cover layer toggle
  document.getElementById('layer-forest').addEventListener('change', (e) => {
    if (e.target.checked) {
      state.layers.forestCover.addTo(state.map);
    } else {
      state.map.removeLayer(state.layers.forestCover);
    }
  });

  // Forest loss layer toggle
  document.getElementById('layer-loss').addEventListener('change', (e) => {
    if (e.target.checked) {
      state.layers.forestLoss.addTo(state.map);
    } else {
      state.map.removeLayer(state.layers.forestLoss);
    }
  });

  // States layer toggle
  document.getElementById('layer-states').addEventListener('change', (e) => {
    if (e.target.checked && state.layers.states) {
      state.layers.states.addTo(state.map);
    } else if (state.layers.states) {
      state.map.removeLayer(state.layers.states);
    }
  });

  // Districts layer toggle
  document.getElementById('layer-districts').addEventListener('change', (e) => {
    if (e.target.checked && state.layers.districts) {
      state.layers.districts.addTo(state.map);
    } else if (state.layers.districts) {
      state.map.removeLayer(state.layers.districts);
    }
  });

  // Eco route layer toggle
  document.getElementById('layer-eco-route').addEventListener('change', (e) => {
    if (e.target.checked && state.layers.route) {
      state.layers.route.addTo(state.map);
    } else if (state.layers.route) {
      state.map.removeLayer(state.layers.route);
    }
  });

  // Direct route layer toggle
  document.getElementById('layer-direct-route').addEventListener('change', (e) => {
    if (e.target.checked && state.layers.routeDirect) {
      state.layers.routeDirect.addTo(state.map);
    } else if (state.layers.routeDirect) {
      state.map.removeLayer(state.layers.routeDirect);
    }
  });

  // Alternative routes layer toggle (C4)
  const altRouteToggle = document.getElementById('layer-alt-route');
  if (altRouteToggle) {
    altRouteToggle.addEventListener('change', (e) => {
      if (e.target.checked && state.layers.routeAlt) {
        state.layers.routeAlt.addTo(state.map);
      } else if (state.layers.routeAlt) {
        state.map.removeLayer(state.layers.routeAlt);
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
        } else if (getSelectedRegionGeometry() || state.data.lastEcoRouteCorridor) {
          runRegionChangeDetection();
        } else {
          e.target.checked = false;
          const infoDiv = document.getElementById('layer-info');
          if (infoDiv) {
            infoDiv.replaceChildren(
              createEl('p', 'placeholder', 'Select a state/district or generate a route, then run Detect Clearings & Roads.')
            );
          }
        }
      } else if (state.layers.clearings) {
        state.map.removeLayer(state.layers.clearings);
      }
    });
  }

  // Add click handlers for layers to show info
  setupLayerClickHandlers();
}

function setupLayerClickHandlers() {
  // States layer - click to show info (guard against duplicate bindings)
  if (state.layers.states) {
    state.layers.states.eachLayer(layer => {
      if (layer._fwInfoBound) return;
      layer._fwInfoBound = true;
      layer.on('click', (e) => {
        showLayerInfo('state', layer.feature);
        e.originalEvent.stopPropagation();
      });
    });
  }

  // Districts layer - click to show info (guard against duplicate bindings)
  if (state.layers.districts) {
    state.layers.districts.eachLayer(layer => {
      if (layer._fwInfoBound) return;
      layer._fwInfoBound = true;
      layer.on('click', (e) => {
        showLayerInfo('district', layer.feature);
        e.originalEvent.stopPropagation();
      });
    });
  }

  // Route layers - click to show comparison info
  if (state.layers.route && !state.layers.route._fwInfoBound) {
    state.layers.route._fwInfoBound = true;
    state.layers.route.on('click', (e) => {
      showLayerInfo('route', state.layers.route.feature || { properties: { type: 'eco' } });
      e.originalEvent.stopPropagation();
    });
  }
  if (state.layers.routeDirect && !state.layers.routeDirect._fwInfoBound) {
    state.layers.routeDirect._fwInfoBound = true;
    state.layers.routeDirect.on('click', (e) => {
      showLayerInfo('route', state.layers.routeDirect.feature || { properties: { type: 'direct' } });
      e.originalEvent.stopPropagation();
    });
  }
}

function showLayerInfo(type, feature) {
  const infoDiv = document.getElementById('layer-info');
  const props = feature?.properties || {};
  const name = props.ADM1_NAME || props.ADM2_NAME ||
               props.NAME_1 || props.NAME_2 || 'Unknown';

  let html = '';

  const ecoIcon = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2v20M12 2l-6 6h12l-6 6"/></svg>`;
  const directIcon = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M12 5v14"/></svg>`;
  const altIcon = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="16 3 21 3 21 8"/><line x1="4" y1="20" x2="21" y2="3"/></svg>`;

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
    const resultsDiv = document.getElementById('route-results');
    const isEco = props.type === 'eco';
    const isAlt = props.type === 'alt';

    if (isAlt) {
      const altLabel = Number.isInteger(props.altIndex) ? `Alternative Route ${props.altIndex + 1}` : 'Alternative Route';
      const altDist = escapeHtml(`${formatNumber(props.distanceKm, 1)} km`);
      const altForest = escapeHtml(`${formatNumber(props.forestCrossedHa)} ha`);
      const altOverlap = escapeHtml(`${formatNumber(props.corridorOverlapPct, 1)}%`);
      html = `
        <div class="layer-detail">
          <h5>${altIcon} ${escapeHtml(altLabel)}</h5>
          <div class="detail-row">
            <span class="detail-label">Distance</span>
            <span class="detail-value">${altDist}</span>
          </div>
          <div class="detail-row">
            <span class="detail-label">Forest Crossed</span>
            <span class="detail-value">${altForest}</span>
          </div>
          <div class="detail-row">
            <span class="detail-label">Corridor Overlap</span>
            <span class="detail-value">${altOverlap}</span>
          </div>
        </div>
      `;
    } else {
      const ecoMetric = resultsDiv.querySelector('.route-option.eco .route-metric:nth-child(2) .value');
      const directMetric = resultsDiv.querySelector('.route-option.direct .route-metric:nth-child(2) .value');
      const ecoDist = resultsDiv.querySelector('.route-option.eco .route-metric:nth-child(1) .value');
      const directDist = resultsDiv.querySelector('.route-option.direct .route-metric:nth-child(1) .value');

      const forestCrossed = escapeHtml(isEco ? (ecoMetric?.textContent || '—') : (directMetric?.textContent || '—'));
      const distance = escapeHtml(isEco ? (ecoDist?.textContent || '—') : (directDist?.textContent || '—'));

      html = `
        <div class="layer-detail">
          <h5>${isEco ? ecoIcon + ' Eco-Friendly Route' : directIcon + ' Direct Route'}</h5>
          <div class="detail-row">
            <span class="detail-label">Distance</span>
            <span class="detail-value">${distance}</span>
          </div>
          <div class="detail-row">
            <span class="detail-label">Forest Crossed</span>
            <span class="detail-value">${forestCrossed}</span>
          </div>
          <p style="margin-top: 8px; font-size: 0.8rem; color: var(--text-muted);">
            Toggle visibility in the layer list above
          </p>
        </div>
      `;
    }
  } else if (type === 'clearing') {
    const areaHa = props.areaHa ?? props.area_ha;
    const kind = props.isLinear || props.type === 'linear' ? 'Linear / Road Clearing' : 'Clearing Patch';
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
    html = `<p class="placeholder">No details available for this layer</p>`;
  }

  infoDiv.innerHTML = html;
}

// Update setupLayerClickHandlers when layers are added/removed
function refreshLayerClickHandlers() {
  setupLayerClickHandlers();
}

// ============================================
// UI Initialization
// ============================================
function initUI() {
  // Close pane button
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

    // Clear selection highlight
    if (state.ui.selectedState) {
      state.ui.selectedState.setStyle(stateStyle(state.ui.selectedState.feature));
      state.ui.selectedState = null;
    }
    if (state.ui.selectedDistrict) {
      state.ui.selectedDistrict.setStyle(districtStyle(state.ui.selectedDistrict.feature));
      state.ui.selectedDistrict = null;
    }
  });

  // Change detection button in left pane
  const detectBtn = document.getElementById('detect-clearings-btn');
  if (detectBtn) {
    detectBtn.addEventListener('click', runRegionChangeDetection);
  }

  // Route tool
  initRouteTool();

  // Layer tool
  initLayerTool();

  // Handle window resize for chart (debounced, redraw from cached trend data)
  window.addEventListener('resize', debounce(() => {
    if (window.trendChartInstance && state.ui.leftPaneOpen && state.data.currentTrendData) {
      renderTrendChart(state.data.currentTrendData);
    }
  }, 200));
}

function onZoomChange() {
  // Could adjust layer visibility based on zoom
  const zoom = state.map.getZoom();
  console.log(`Zoom changed to ${zoom}`);
}

function showError(message) {
  const container = document.getElementById('metrics-body') || document.getElementById('pane-content');
  const errDiv = document.createElement('div');
  errDiv.className = 'placeholder';
  errDiv.style.color = '#c62828';
  errDiv.textContent = message;
  container.replaceChildren(errDiv);
  document.getElementById('left-pane').classList.remove('hidden');
  state.ui.leftPaneOpen = true;
}

// ============================================
// Initialize on DOM ready
// ============================================
document.addEventListener('DOMContentLoaded', initMap);

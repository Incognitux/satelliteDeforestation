/**
 * ForestWatch — Main Map Application
 * India forest cover map with eco-friendly route tool
 */

// ============================================
// Configuration
// ============================================
const CONFIG = {
  // India bounds: [south, west, north, east] - expanded for more forgiving panning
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

// ============================================
// State
// ============================================
const state = {
  map: null,
  layers: {
    base: null,
    forestCover: null,
    states: null,
    districts: null,
    route: null,
    routeDirect: null,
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
    districts: null
  },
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
    maxBoundsViscosity: 0.3,
    zoomControl: false,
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
// Legend (now in header dropdown)
// ============================================
// Legend is rendered in header dropdown via populateLegendDropdown()
// Leaflet legend control is no longer used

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
      name: f.properties.ADM1_NAME || f.properties.NAME_1,
      type: 'state',
      geometry: f.geometry
    })));

  } catch (error) {
    console.error('Error loading state boundaries:', error);
    // Fallback: show error in UI
    showError('Failed to load state boundaries. Please check backend.');
  }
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
        layer.bindTooltip(name, { sticky: true, direction: 'top' }).openTooltip();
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
async function loadDistrictBoundaries(stateName) {
  try {
    const response = await fetch(`${CONFIG.apiBase}/districts?state=${encodeURIComponent(stateName)}`);
    if (!response.ok) throw new Error('Failed to load districts');

    const geojson = await response.json();
    state.data.districts = geojson;

    // Remove previous districts layer
    if (state.layers.districts) {
      state.map.removeLayer(state.layers.districts);
    }

    const districtsLayer = L.geoJSON(geojson, {
      style: districtStyle,
      onEachFeature: (feature, layer) => {
        onEachDistrictFeature(feature, layer);
        // Add click handler for layer info
        layer.on('click', (e) => {
          showLayerInfo('district', feature);
          e.originalEvent.stopPropagation();
        });
      }
    }).addTo(state.map);

    state.layers.districts = districtsLayer;
    console.log(`Loaded ${geojson.features.length} districts for ${stateName}`);

    // Update search with districts
    updateSearchWithDistricts(geojson.features);

    // Refresh layer click handlers if layer tool is open
    if (state.ui.layerToolOpen) {
      refreshLayerClickHandlers();
    }

  } catch (error) {
    console.error('Error loading district boundaries:', error);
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
      // Show tooltip with forest cover (will be fetched)
      if (!state.ui.routeMode) {
        layer.bindTooltip(name, { sticky: true, direction: 'top' }).openTooltip();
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
  const content = document.getElementById('pane-content');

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
  pane.classList.remove('hidden');
  state.ui.leftPaneOpen = true;

  // Start async metrics job (with region info for cache lookup)
  try {
    const geometry = feature.geometry;
    const regionType = type === 'state' ? 'state' : 'district';
    const stateName = type === 'district' ? state.ui.selectedState?.feature?.properties?.ADM1_NAME : null;

    const response = await fetch(`${CONFIG.apiBase}/metrics`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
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

    // If cached, jobData will have the metrics directly (no job_id)
    if (jobData.fromCache) {
      renderMetrics(content, jobData, name);
    } else {
      state.metricsJob = jobData.job_id;
      // Poll for results
      await pollMetricsJob(jobData.job_id, content, name);
    }

    // Load districts in background (non-blocking) if state clicked
    if (type === 'state') {
      loadDistrictBoundaries(name); // don't await - render metrics first
    }

  } catch (error) {
    console.error('Error fetching metrics:', error);
    content.innerHTML = '<div class="placeholder" style="color: #c62828;">Failed to load metrics. Please try again.</div>';
  }
}

async function pollMetricsJob(jobId, content, regionName) {
  const maxAttempts = 180; // 90 seconds max (500ms intervals)
  let attempts = 0;

  while (attempts < maxAttempts) {
    await new Promise(resolve => setTimeout(resolve, 500));
    attempts++;

    try {
      const response = await fetch(`${CONFIG.apiBase}/metrics/status/${jobId}`);
      if (!response.ok) continue;

      const job = await response.json();

      if (job.status === 'completed') {
        renderMetrics(content, job.result, regionName);
        return;
      } else if (job.status === 'failed') {
        content.innerHTML = `<div class="placeholder" style="color: #c62828;">Failed: ${job.error || 'Unknown error'}</div>`;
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
      console.error('Polling error:', error);
    }
  }

  content.innerHTML = '<div class="placeholder" style="color: #c62828;">Request timed out. Please try again.</div>';
}

function renderMetrics(container, metrics, regionName) {
  const {
    forestAreaHa,
    forestCoverPct,
    annualLossHa,
    trendData
  } = metrics;

  let html = `
    <div class="metrics-grid">
      <div class="metric-card">
        <div class="metric-label">Forest Area</div>
        <div class="metric-value">${forestAreaHa?.toLocaleString() || '—'}<span class="metric-unit">ha</span></div>
      </div>
      <div class="metric-card">
        <div class="metric-label">Forest Cover</div>
        <div class="metric-value">${forestCoverPct?.toFixed(1) || '—'}<span class="metric-unit">%</span></div>
      </div>
      <div class="metric-card">
        <div class="metric-label">Annual Loss (avg)</div>
        <div class="metric-value">${annualLossHa?.toLocaleString() || '—'}<span class="metric-unit">ha/yr</span></div>
      </div>
      <div class="metric-card">
        <div class="metric-label">Net Change (2015-2024)</div>
        <div class="metric-value" style="color: ${(metrics.netChangeHa || 0) < 0 ? '#c62828' : '#2d6a4f'}">
          ${metrics.netChangeHa?.toLocaleString() || '—'}<span class="metric-unit">ha</span>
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
    const years = parseInt(e.target.value);
    const yearEnd = 2024;
    const yearStart = yearEnd - years + 1;

    try {
      const isState = !!state.ui.selectedState;
      const geometry = isState ? state.ui.selectedState?.feature?.geometry :
                                 state.ui.selectedDistrict?.feature?.geometry;
      const name = isState ? state.ui.selectedState?.feature?.properties?.ADM1_NAME :
                           state.ui.selectedDistrict?.feature?.properties?.ADM2_NAME;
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
      // If cached, use directly; else poll
      if (jobData.fromCache) {
        renderTrendChart(jobData.trendData);
      } else {
        const result = await pollMetricsJobSimple(jobData.job_id);
        if (result) {
          renderTrendChart(result.trendData);
        }
      }
    } catch (error) {
      console.error('Error updating trend:', error);
    }
  });
}

async function pollMetricsJobSimple(jobId) {
  const maxAttempts = 180; // 90 seconds max
  let attempts = 0;

  while (attempts < maxAttempts) {
    await new Promise(resolve => setTimeout(resolve, 500));
    attempts++;

    try {
      const response = await fetch(`${CONFIG.apiBase}/metrics/status/${jobId}`);
      if (!response.ok) continue;

      const job = await response.json();

      if (job.status === 'completed') {
        return job.result;
      } else if (job.status === 'failed') {
        console.error('Metrics job failed:', job.error);
        return null;
      }
    } catch (error) {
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

  const stateIcon = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2v20M12 2l-6 6h12l-6 6"/></svg>`;
  const districtIcon = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/></svg>`;

  input.addEventListener('input', (e) => {
    const query = e.target.value.toLowerCase().trim();
    if (query.length < 1) {
      results.classList.add('hidden');
      return;
    }

    const matches = state.searchItems.filter(item =>
      item.name.toLowerCase().includes(query)
    ).slice(0, 10);

    if (matches.length === 0) {
      results.classList.add('hidden');
      return;
    }

    results.innerHTML = matches.map(item => {
      const icon = item.type === 'state' ? stateIcon : districtIcon;
      return `
        <div class="search-result-item" data-type="${item.type}" data-name="${item.name}">
          <span class="result-icon">${icon}</span>
          <div class="result-info">
            <div class="result-name">${item.name}</div>
            <div class="result-type">${item.type}</div>
          </div>
        </div>
      `;
    }).join('');

    results.classList.remove('hidden');

    // Add click handlers
    results.querySelectorAll('.search-result-item').forEach(el => {
      el.addEventListener('click', () => {
        const name = el.dataset.name;
        const type = el.dataset.type;
        selectSearchResult(name, type);
      });
    });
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
function initRouteTool() {
  const toggleBtn = document.getElementById('toggle-route');
  const routeTool = document.getElementById('route-tool');
  const closeBtn = document.getElementById('close-route');
  const startInput = document.getElementById('start-point');
  const endInput = document.getElementById('end-point');
  const generateBtn = document.getElementById('generate-route');
  const clearBtn = document.getElementById('clear-route');

  toggleBtn.addEventListener('click', () => {
    state.ui.routeToolOpen = !state.ui.routeToolOpen;
    routeTool.classList.toggle('hidden', !state.ui.routeToolOpen);
    toggleBtn.setAttribute('aria-expanded', state.ui.routeToolOpen);

    // Close layer tool if opening route tool
    if (state.ui.routeToolOpen && state.ui.layerToolOpen) {
      state.ui.layerToolOpen = false;
      document.getElementById('layer-tool').classList.add('hidden');
      document.getElementById('toggle-layers').setAttribute('aria-expanded', 'false');
    }
  });

  closeBtn.addEventListener('click', () => {
    state.ui.routeToolOpen = false;
    routeTool.classList.add('hidden');
    toggleBtn.setAttribute('aria-expanded', 'false');
  });

  startInput.addEventListener('click', () => enterRouteMode('start'));
  endInput.addEventListener('click', () => enterRouteMode('end'));

  generateBtn.addEventListener('click', generateRoute);
  clearBtn.addEventListener('click', clearRoute);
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

async function generateRoute() {
  const startInput = document.getElementById('start-point');
  const endInput = document.getElementById('end-point');
  const infraSelect = document.getElementById('infrastructure-type');
  const modeSelect = document.getElementById('routing-mode');
  const bufferInput = document.getElementById('routing-buffer');
  const resolutionSelect = document.getElementById('routing-resolution');
  const includeProtected = document.getElementById('include-protected');
  const includeCorridors = document.getElementById('include-corridors');
  const includeRivers = document.getElementById('include-rivers');
  const includeSlope = document.getElementById('include-slope');
  const generateBtn = document.getElementById('generate-route');
  const resultsDiv = document.getElementById('route-results');
  const geotiffStatus = document.getElementById('geotiff-status');

  const startLat = parseFloat(startInput.dataset.lat);
  const startLng = parseFloat(startInput.dataset.lng);
  const endLat = parseFloat(endInput.dataset.lat);
  const endLng = parseFloat(endInput.dataset.lng);

  if (!startLat || !endLat) return;

  const routingMode = modeSelect?.value || 'local';
  const bufferKm = parseFloat(bufferInput?.value) || 2;
  const resolution = parseInt(resolutionSelect?.value) || 100;

  generateBtn.disabled = true;
  generateBtn.textContent = 'Generating...';
  resultsDiv.classList.add('hidden');
  if (geotiffStatus) geotiffStatus.classList.add('hidden');

  try {
    let data;

    if (routingMode === 'geotiff') {
      // Two-step process: export then route
      geotiffStatus.classList.remove('hidden');
      geotiffStatus.innerHTML = '<div class="loading-spinner-small"></div> Exporting cost surface to GeoTIFF (this may take 1-3 minutes)...';

      // Step 1: Export cost grid
      const exportResponse = await fetch(`${CONFIG.apiBase}/route/export`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          start: [startLng, startLat],
          end: [endLng, endLat],
          infrastructure_type: infraSelect.value,
          buffer_km: bufferKm,
          routing_scale: resolution,
          include_protected: includeProtected?.checked ?? true,
          include_corridors: includeCorridors?.checked ?? true,
          include_rivers: includeRivers?.checked ?? false,
          include_slope: includeSlope?.checked ?? true
        })
      });

      if (!exportResponse.ok) {
        const error = await exportResponse.json();
        throw new Error(error.detail || 'Failed to start export');
      }

      const exportData = await exportResponse.json();
      const taskId = exportData.task_id;

      // Step 2: Poll for export completion
      geotiffStatus.innerHTML = '<div class="loading-spinner-small"></div> Export running... checking status every 10s';

      let exportComplete = false;
      for (let attempt = 0; attempt < 30; attempt++) { // Max 5 minutes
        await new Promise(resolve => setTimeout(resolve, 10000));
        const statusResponse = await fetch(`${CONFIG.apiBase}/route/export/status/${taskId}`);
        const statusData = await statusResponse.json();

        if (statusData.status === 'completed' || statusData.state === 'COMPLETED') {
          exportComplete = true;
          geotiffStatus.innerHTML = '✅ Export complete! Computing route...';
          break;
        } else if (statusData.status === 'failed' || statusData.state === 'FAILED') {
          throw new Error(`Export failed: ${statusData.error_message || 'Unknown error'}`);
        }
        geotiffStatus.innerHTML = `<div class="loading-spinner-small"></div> Export running... (${(attempt + 1) * 10}s elapsed)`;
      }

      if (!exportComplete) {
        throw new Error('Export timed out. Check Google Drive for the GeoTIFF and try routing from file.');
      }

      // Step 3: Route from GeoTIFF
      // Note: User must manually download the GeoTIFF from Google Drive to the server
      // For now, we'll show instructions
      const expectedFilename = `${exportData.task_name}.tif`;
      geotiffStatus.innerHTML = `
        <strong>Export complete!</strong>
        <p>Download <code>${expectedFilename}</code> from Google Drive → ForestWatch_Routing folder</p>
        <p>Place it in <code>data/routing_exports/</code> on the server, then click "Route from GeoTIFF" below.</p>
        <button id="route-from-geotiff-btn" class="btn btn-secondary" style="margin-top: 8px;">
          Route from GeoTIFF (after manual download)
        </button>
      `;

      // Add handler for the route-from-geotiff button
      const routeFromGeoTiffBtn = document.getElementById('route-from-geotiff-btn');
      if (routeFromGeoTiffBtn) {
        routeFromGeoTiffBtn.addEventListener('click', async () => {
          geotiffStatus.innerHTML = '<div class="loading-spinner-small"></div> Computing route from GeoTIFF...';
          try {
            const routeResponse = await fetch(`${CONFIG.apiBase}/route/from-geotiff`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({
                start: [startLng, startLat],
                end: [endLng, endLat],
                infrastructure_type: infraSelect.value,
                cost_tiff_path: `data/routing_exports/${expectedFilename}`,
                corridor_width_m: 2000
              })
            });

            if (!routeResponse.ok) {
              const error = await routeResponse.json();
              throw new Error(error.detail || 'Failed to generate route from GeoTIFF');
            }

            data = await routeResponse.json();

            // Render routes
            renderRoute(data.ecoRoute, 'eco');
            renderRoute(data.directRoute, 'direct');
            showRouteComparison(data.comparison);

            geotiffStatus.innerHTML = '✅ Route computed from GeoTIFF!';
            resultsDiv.classList.remove('hidden');

          } catch (error) {
            console.error('GeoTIFF routing error:', error);
            geotiffStatus.innerHTML = `<span style="color: #c62828;">Failed: ${error.message}</span>`;
          }
        });
      }

      return; // Exit early - user needs to download GeoTIFF first

    } else if (routingMode === 'local') {
      // Local Dijkstra with sampleRectangle (2km buffer)
      const response = await fetch(`${CONFIG.apiBase}/route`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          start: [startLng, startLat],
          end: [endLng, endLat],
          infrastructure_type: infraSelect.value,
          use_local_routing: true
        })
      });

      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.detail || 'Failed to generate route');
      }

      data = await response.json();

    } else {
      // GEE Detour (MVP)
      const response = await fetch(`${CONFIG.apiBase}/route`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          start: [startLng, startLat],
          end: [endLng, endLat],
          infrastructure_type: infraSelect.value,
          use_local_routing: false
        })
      });

      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.detail || 'Failed to generate route');
      }

      data = await response.json();
    }

    // Render eco route
    renderRoute(data.ecoRoute, 'eco');
    // Render direct route
    renderRoute(data.directRoute, 'direct');

    // Show comparison
    showRouteComparison(data.comparison);

  } catch (error) {
    console.error('Route generation error:', error);
    alert(`Failed to generate route: ${error.message}`);
  } finally {
    generateBtn.disabled = false;
    generateBtn.textContent = 'Generate Route';
  }
}

function renderRoute(routeData, type) {
  // Remove existing route layer of this type
  const layerKey = type === 'eco' ? 'route' : 'routeDirect';
  if (state.layers[layerKey]) {
    state.map.removeLayer(state.layers[layerKey]);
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
      // Click handler for layer info
      layer.on('click', (e) => {
        showLayerInfo('route', feature);
        e.originalEvent.stopPropagation();
      });
    }
  }).addTo(state.map);

  state.layers[layerKey] = routeLayer;

  // Fit map to show both routes
  if (state.layers.route && state.layers.routeDirect) {
    const bounds = L.featureGroup([state.layers.route, state.layers.routeDirect]).getBounds();
    state.map.fitBounds(bounds, { padding: [50, 50], maxZoom: 12 });
  } else if (state.layers[layerKey]) {
    state.map.fitBounds(state.layers[layerKey].getBounds(), { padding: [50, 50], maxZoom: 12 });
  }

  // Show route layers group in layer control
  document.getElementById('route-layers-group').style.display = 'block';
  if (type === 'eco') {
    document.getElementById('layer-eco-route').checked = true;
  } else {
    document.getElementById('layer-direct-route').checked = true;
  }
}

function showRouteComparison(comparison) {
  const resultsDiv = document.getElementById('route-results');

  if (!comparison) {
    resultsDiv.classList.add('hidden');
    return;
  }

  const { eco, direct } = comparison;

const ecoIcon = `<svg viewBox="0 0 24 24" width="1em" height="2em" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:-0.125em"><path d="M12 2v20M12 2l-6 6h12l-6 6"/></svg>`;

const directIcon = `<svg viewBox="0 0 24 24" width="1em" height="2em" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:-0.125em"><path d="M5 12h14M12 5v14"/></svg>`;

  resultsDiv.innerHTML = `
    <div class="route-comparison-title">Route Comparison</div>
    <div class="route-comparison">
      <div class="route-option eco">
        <h4>${ecoIcon}<span>Eco-Friendly Route</span></h4>
        <div class="route-metrics">
          <div class="route-metric"><span class="label">Distance</span><span class="value">${eco.distanceKm?.toFixed(1) || '—'} km</span></div>
          <div class="route-metric"><span class="label">Forest Crossed</span><span class="value">${eco.forestCrossedHa?.toLocaleString() || '—'} ha</span></div>
          <div class="route-metric"><span class="label">Est. Impact</span><span class="value">${eco.impactScore || '—'}</span></div>
        </div>
      </div>
      <div class="route-option direct">
        <h4>${directIcon}<span>Direct Route</span></h4>
        <div class="route-metrics">
          <div class="route-metric"><span class="label">Distance</span><span class="value">${direct.distanceKm?.toFixed(1) || '—'} km</span></div>
          <div class="route-metric"><span class="label">Forest Crossed</span><span class="value">${direct.forestCrossedHa?.toLocaleString() || '—'} ha</span></div>
          <div class="route-metric"><span class="label">Est. Impact</span><span class="value">${direct.impactScore || '—'}</span></div>
        </div>
      </div>
    </div>
    <div class="route-savings">
      <strong>Savings:</strong> ${comparison.savings?.forestHa?.toLocaleString() || '—'} ha less forest crossed
      (${comparison.savings?.percentReduction?.toFixed(1) || '—'}% reduction)
    </div>
  `;

  resultsDiv.classList.remove('hidden');
}

function clearRoute() {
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
  document.getElementById('route-layers-group').style.display = 'none';
  document.getElementById('layer-eco-route').checked = false;
  document.getElementById('layer-direct-route').checked = false;
}

// ============================================
// Layer Control (F1: Interactive Report View)
// ============================================
function initLayerTool() {
  const toggleBtn = document.getElementById('toggle-layers');
  const layerTool = document.getElementById('layer-tool');
  const closeBtn = document.getElementById('close-layers');

  toggleBtn.addEventListener('click', () => {
    state.ui.layerToolOpen = !state.ui.layerToolOpen;
    layerTool.classList.toggle('hidden', !state.ui.layerToolOpen);
    toggleBtn.setAttribute('aria-expanded', state.ui.layerToolOpen);

    // Close route tool if opening layer tool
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

  // Add click handlers for layers to show info
  setupLayerClickHandlers();
}

function setupLayerClickHandlers() {
  // States layer - click to show info
  if (state.layers.states) {
    state.layers.states.eachLayer(layer => {
      layer.on('click', (e) => {
        showLayerInfo('state', layer.feature);
        e.originalEvent.stopPropagation();
      });
    });
  }

  // Districts layer - click to show info
  if (state.layers.districts) {
    state.layers.districts.eachLayer(layer => {
      layer.on('click', (e) => {
        showLayerInfo('district', layer.feature);
        e.originalEvent.stopPropagation();
      });
    });
  }

  // Route layers - click to show comparison info
  if (state.layers.route) {
    state.layers.route.on('click', (e) => {
      showLayerInfo('route', state.layers.route.feature || { properties: { type: 'eco' } });
      e.originalEvent.stopPropagation();
    });
  }
  if (state.layers.routeDirect) {
    state.layers.routeDirect.on('click', (e) => {
      showLayerInfo('route', state.layers.routeDirect.feature || { properties: { type: 'direct' } });
      e.originalEvent.stopPropagation();
    });
  }
}

function showLayerInfo(type, feature) {
  const infoDiv = document.getElementById('layer-info');
  const name = feature.properties.ADM1_NAME || feature.properties.ADM2_NAME ||
               feature.properties.NAME_1 || feature.properties.NAME_2 || 'Unknown';

  let html = '';

  const ecoIcon = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2v20M12 2l-6 6h12l-6 6"/></svg>`;
  const directIcon = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M12 5v14"/></svg>`;

  if (type === 'state' || type === 'district') {
    html = `
      <div class="layer-detail">
        <h5>${name} (${type === 'state' ? 'State' : 'District'})</h5>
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
    // Get route comparison data from the route results
    const resultsDiv = document.getElementById('route-results');
    const isEco = feature.properties?.type === 'eco';

    // Try to extract metrics from the displayed comparison
    const ecoMetric = resultsDiv.querySelector('.route-option.eco .route-metric:nth-child(2) .value');
    const directMetric = resultsDiv.querySelector('.route-option.direct .route-metric:nth-child(2) .value');
    const ecoDist = resultsDiv.querySelector('.route-option.eco .route-metric:nth-child(1) .value');
    const directDist = resultsDiv.querySelector('.route-option.direct .route-metric:nth-child(1) .value');

    const forestCrossed = isEco ? (ecoMetric?.textContent || '—') : (directMetric?.textContent || '—');
    const distance = isEco ? (ecoDist?.textContent || '—') : (directDist?.textContent || '—');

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
    document.getElementById('left-pane').classList.add('hidden');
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

  // Custom zoom controls
  document.getElementById('zoom-in').addEventListener('click', () => {
    state.map.zoomIn();
  });
  document.getElementById('zoom-out').addEventListener('click', () => {
    state.map.zoomOut();
  });

  // Legend dropdown toggle
  const legendToggle = document.getElementById('toggle-legend');
  const legendDropdown = document.getElementById('legend-dropdown');
  legendToggle.addEventListener('click', () => {
    const isHidden = legendDropdown.classList.toggle('hidden');
    legendToggle.setAttribute('aria-pressed', !isHidden);
  });

  // Close legend dropdown on click outside
  document.addEventListener('click', (e) => {
    if (!legendToggle.contains(e.target) && !legendDropdown.contains(e.target)) {
      legendDropdown.classList.add('hidden');
      legendToggle.setAttribute('aria-pressed', 'false');
    }
  });

  // Populate legend dropdown
  populateLegendDropdown();

  // Route tool
  initRouteTool();

  // Layer tool
  initLayerTool();

  // Handle window resize for chart
  window.addEventListener('resize', () => {
    if (window.trendChartInstance && state.ui.leftPaneOpen) {
      // Re-render chart on resize
      const canvas = document.getElementById('trend-chart');
      if (canvas) {
        // Trigger re-render by dispatching change event
        const select = document.getElementById('trend-period');
        if (select) select.dispatchEvent(new Event('change'));
      }
    }
  });
}

function populateLegendDropdown() {
  const container = document.querySelector('.legend-dropdown-inner');
  if (!container) return;

  container.innerHTML = `
    <div class="legend-title">Forest Cover</div>
    <div class="legend-items-row">
      <div class="legend-item"><span class="legend-color" style="background: #C1CEB1;"></span>Dense</div>
      <div class="legend-item"><span class="legend-color" style="background: #D4DDC7;"></span>Moderate</div>
      <div class="legend-item"><span class="legend-color" style="background: #E4EBDA;"></span>Sparse</div>
      <div class="legend-item"><span class="legend-color" style="background: #F9F8F4;"></span>Non-Forest</div>
    </div>
  `;
}

function onZoomChange() {
  // Could adjust layer visibility based on zoom
  const zoom = state.map.getZoom();
  console.log(`Zoom changed to ${zoom}`);
}

function showError(message) {
  const container = document.getElementById('pane-content');
  container.innerHTML = `<div class="placeholder" style="color: #c62828;">${message}</div>`;
  document.getElementById('left-pane').classList.remove('hidden');
}

// ============================================
// Initialize on DOM ready
// ============================================
document.addEventListener('DOMContentLoaded', initMap);

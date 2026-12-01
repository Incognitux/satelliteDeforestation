# Setup Guide

## Prerequisites

- Python 3.10+ (TBD — confirm in D3)
- Google Cloud project with Earth Engine API enabled
- Earth Engine account registered (https://earthengine.google.com/)

## Installation

```bash
# Clone the repo
git clone <repo-url>
cd satelliteDeforestation

# Create virtual environment
python -m venv .venv
source .venv/bin/activate

# Install dependencies
pip install -e .
```

## Earth Engine Authentication

### First time (local development)

```bash
python init.py
```

This will open a browser for OAuth authorization. After authorizing, the credentials are cached locally.

### Using a service account (for server/backend)

1. Create a service account in Google Cloud Console
2. Grant it Earth Engine access
3. Download the JSON key
4. Set environment variable:
   ```bash
   export GOOGLE_APPLICATION_CREDENTIALS=/path/to/key.json
   export EE_PROJECT=your-project-id
   ```
5. In code, use:
   ```python
   import ee
   ee.Initialize(project=os.environ.get('EE_PROJECT'))
   ```

## Running the GEE Check Notebook

```bash
jupyter notebook notebooks/00_gee_check.ipynb
```

This notebook initializes Earth Engine and prints a simple result (e.g., Sentinel-2 image count over India).

## Project Structure

```
scripts/      # Reusable GEE/Python processing steps
notebooks/    # Exploration and analysis
webmap/       # Interactive map report (frontend + backend)
data/         # Small inputs only
docs/         # Decisions, setup, logs
```

## Key Conventions

- **GEE first** — Always try Google Earth Engine before local processing
- **No hardcoded study areas** — All pipeline functions take AOI as parameter
- **Area in hectares** — Report areas in hectares; state CRS and resolution
- **Credentials never committed** — Use environment variables or local config

## Troubleshooting

### "EE Exception: User memory limit exceeded"
- Reduce image collection size (filter by date, bounds, cloud cover)
- Use `.reduceRegion()` with appropriate scale instead of exporting large images

### "Permission denied" on EE Initialize
- Check `GOOGLE_APPLICATION_CREDENTIALS` is set correctly
- Verify the service account has Earth Engine API enabled in Cloud Console
- For OAuth: re-run `python init.py` to refresh token

### Module import errors
- Ensure virtual environment is activated: `source .venv/bin/activate`
- Reinstall: `pip install -e .`
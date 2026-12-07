# import os
# import ee
#
#
# def init_earth_engine() -> None:
#     """Authenticate and initialize Earth Engine using EE_PROJECT from environment."""
#     project = os.environ.get("EE_PROJECT")
#     if not project:
#         raise RuntimeError(
#             "EE_PROJECT environment variable is not set. "
#             "Set EE_PROJECT=<your-gcp-project-id> before running init.py."
#         )
#     ee.Authenticate()  # The browser will open for authorization on first run
#     ee.Initialize(project=project)
#
#
# if __name__ == "__main__":
#     init_earth_engine()
import ee

# Authenticate (browser will open automatically)
ee.Authenticate()

# Initialize with your project ID
ee.Initialize(project='satellitedata-515017')

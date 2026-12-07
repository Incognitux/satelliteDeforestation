"""
Accuracy Assessment Module (Task M2 Scaffold) — Confusion matrix & GEE point sampling.

GEE / Local Boundary:
    Runs in: GEE (sampling) + Local (confusion matrix metrics).
    - GEE (`extract_predictions_from_gee`): Samples Hansen GFC predicted forest/non-forest
      labels at user-supplied GPS ground-truth point geometries via `ee.Image.sampleRegions`.
      Only small tabular feature properties are transferred locally; no rasters are pulled.
    - Local (`compute_confusion_matrix`, `evaluate_accuracy_metrics`): Computes overall
      accuracy, producer's accuracy, user's accuracy, Cohen's kappa, and the confusion
      matrix in pure Python.

Pinned Dataset & Target (AGENTS.md & docs/accuracy.md):
    - Forest Cover Dataset: UMD/hansen/global_forest_change_2025_v1_13 (30 m resolution)
    - Target Accuracy: >= 80% overall accuracy (0.80) on real, documented reference samples.
    - Never fabricate or synthesize ground-truth samples; empty reference_samples raises
      ValueError explicitly.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Optional, Sequence

# Pinned dataset & accuracy target
HANSEN_GFC = "UMD/hansen/global_forest_change_2025_v1_13"
INDIA_BOUNDS = [68.0, 6.0, 98.0, 38.0]  # [west, south, east, north]
DEFAULT_CRS = "EPSG:4326"
DEFAULT_SCALE_M = 30
TARGET_OVERALL_ACCURACY = 0.80
HANSEN_MIN_YEAR = 2000
HANSEN_MAX_YEAR = 2024
GAIN_APPLICATION_START_YEAR = 2012  # Hansen cumulative gain is not annual; apply only from 2012+


def compute_confusion_matrix(
    y_true: Sequence[Any],
    y_pred: Sequence[Any],
    labels: Optional[Sequence[Any]] = None,
) -> Dict[str, Any]:
    """
    Compute remote-sensing accuracy metrics and confusion matrix in pure Python.

    Convention:
        confusionMatrix[i][j] = count of samples with reference class labels[i]
        and predicted class labels[j] (rows = reference/true, columns = predicted).

    Args:
        y_true: Sequence of reference (ground-truth) class labels.
        y_pred: Sequence of predicted class labels (same length as y_true).
        labels: Optional ordered class labels. If None, derived from sorted unique values.

    Returns:
        Dict with overallAccuracy, producersAccuracy, usersAccuracy, kappa,
        confusionMatrix, labels, sampleCount, meetsTarget (>= 0.80), targetAccuracy.

    Raises:
        ValueError: If y_true or y_pred is empty or their lengths differ.
    """
    true_list = list(y_true)
    pred_list = list(y_pred)

    if not true_list or not pred_list:
        raise ValueError(
            "y_true and y_pred must be non-empty; cannot compute accuracy without samples."
        )
    if len(true_list) != len(pred_list):
        raise ValueError(
            f"y_true (len={len(true_list)}) and y_pred (len={len(pred_list)}) "
            "must have the same length."
        )

    if labels is None:
        unique_labels = set(true_list) | set(pred_list)
        try:
            ordered_labels: List[Any] = sorted(unique_labels)
        except TypeError:
            ordered_labels = sorted(unique_labels, key=str)
    else:
        ordered_labels = list(labels)
        if not ordered_labels:
            raise ValueError("labels must be non-empty when explicitly provided.")

    label_to_idx = {lbl: idx for idx, lbl in enumerate(ordered_labels)}
    k = len(ordered_labels)
    matrix: List[List[int]] = [[0 for _ in range(k)] for _ in range(k)]

    for t_val, p_val in zip(true_list, pred_list):
        if t_val not in label_to_idx:
            raise ValueError(f"Reference label {t_val!r} not in labels {ordered_labels!r}")
        if p_val not in label_to_idx:
            raise ValueError(f"Predicted label {p_val!r} not in labels {ordered_labels!r}")
        matrix[label_to_idx[t_val]][label_to_idx[p_val]] += 1

    n = len(true_list)
    row_sums = [sum(matrix[i]) for i in range(k)]
    col_sums = [sum(matrix[i][j] for i in range(k)) for j in range(k)]
    diag = [matrix[i][i] for i in range(k)]

    overall_accuracy = sum(diag) / n

    producers_accuracy: Dict[Any, float] = {}
    users_accuracy: Dict[Any, float] = {}
    for i, lbl in enumerate(ordered_labels):
        producers_accuracy[lbl] = round(diag[i] / row_sums[i], 4) if row_sums[i] > 0 else 0.0
        users_accuracy[lbl] = round(diag[i] / col_sums[i], 4) if col_sums[i] > 0 else 0.0

    # Cohen's kappa: (p_o - p_e) / (1 - p_e)
    p_o = overall_accuracy
    p_e = sum(row_sums[i] * col_sums[i] for i in range(k)) / (n * n)
    if abs(1.0 - p_e) < 1e-12:
        kappa = 1.0 if abs(p_o - 1.0) < 1e-12 else 0.0
    else:
        kappa = (p_o - p_e) / (1.0 - p_e)

    return {
        "labels": ordered_labels,
        "confusionMatrix": matrix,
        "overallAccuracy": round(overall_accuracy, 4),
        "producersAccuracy": producers_accuracy,
        "usersAccuracy": users_accuracy,
        "kappa": round(kappa, 4),
        "sampleCount": n,
        "targetAccuracy": TARGET_OVERALL_ACCURACY,
        "meetsTarget": overall_accuracy >= TARGET_OVERALL_ACCURACY,
    }


def _validate_lon_lat_in_india(
    lon_raw: Any,
    lat_raw: Any,
    label: str = "sample",
) -> List[float]:
    """Validate finite numeric [lon, lat] within India bounds."""
    if isinstance(lon_raw, bool) or isinstance(lat_raw, bool):
        raise ValueError(f"{label} coordinates must be numeric.")
    try:
        lon = float(lon_raw)
        lat = float(lat_raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} coordinates must be numeric.") from exc
    if not (math.isfinite(lon) and math.isfinite(lat)):
        raise ValueError(f"{label} coordinates must be finite numbers.")
    if (
        lon < INDIA_BOUNDS[0]
        or lon > INDIA_BOUNDS[2]
        or lat < INDIA_BOUNDS[1]
        or lat > INDIA_BOUNDS[3]
    ):
        raise ValueError(f"{label} must fall within India bounds {INDIA_BOUNDS}.")
    return [lon, lat]


def _validate_coord_array(coords: Any, label: str, depth: int = 0) -> int:
    """Recursively validate GeoJSON coordinate arrays against India bounds."""
    if depth > 6:
        raise ValueError("GeoJSON coordinate nesting exceeds maximum depth.")
    if not isinstance(coords, (list, tuple)):
        raise ValueError(f"{label} coordinates must be arrays.")
    if not coords:
        return 0
    first = coords[0]
    if isinstance(first, (int, float)) and not isinstance(first, bool):
        if len(coords) < 2:
            raise ValueError(f"{label} coordinate position must have at least [lon, lat].")
        _validate_lon_lat_in_india(coords[0], coords[1], label=label)
        return 1
    count = 0
    for item in coords:
        count += _validate_coord_array(item, label=label, depth=depth + 1)
    return count


def _validate_geojson_geometry_in_india(
    geom: Any,
    label: str = "geometry",
    depth: int = 0,
) -> None:
    """Validate a GeoJSON Geometry dict has finite coordinates inside India bounds."""
    if depth > 8:
        raise ValueError("GeoJSON structure nesting exceeds maximum depth.")
    if not isinstance(geom, dict):
        raise ValueError(f"{label} must be a GeoJSON geometry object.")
    gtype = geom.get("type")
    if gtype == "GeometryCollection":
        geoms = geom.get("geometries")
        if not isinstance(geoms, list) or not geoms:
            raise ValueError(f"{label} GeometryCollection must contain at least one geometry.")
        for child in geoms:
            _validate_geojson_geometry_in_india(child, label=label, depth=depth + 1)
        return
    if "coordinates" not in geom:
        raise ValueError(f"{label} must contain 'coordinates'.")
    count = _validate_coord_array(geom["coordinates"], label=label)
    if count == 0:
        raise ValueError(f"{label} must contain at least one coordinate.")


def _validate_common_params(
    year: int,
    tree_cover_threshold: int,
    label_property: str,
    scale: int,
) -> None:
    """Validate common accuracy assessment parameters."""
    if year < HANSEN_MIN_YEAR or year > HANSEN_MAX_YEAR:
        raise ValueError(
            f"year must be within [{HANSEN_MIN_YEAR}, {HANSEN_MAX_YEAR}], got {year}"
        )
    if not (0 <= tree_cover_threshold <= 100):
        raise ValueError(
            f"tree_cover_threshold must be within [0, 100], got {tree_cover_threshold}"
        )
    if not isinstance(label_property, str) or not label_property.strip():
        raise ValueError("label_property must be a non-empty string.")
    if label_property == "predicted_label":
        raise ValueError(
            "label_property cannot be 'predicted_label' (reserved output band name)."
        )
    if scale <= 0:
        raise ValueError(f"scale must be positive, got {scale}")


def _to_geojson_feature_collection(
    samples: Any,
    label_property: str = "label",
) -> Dict[str, Any]:
    """Normalize a GeoJSON FeatureCollection or list of sample dicts into GeoJSON FC."""
    if isinstance(samples, dict):
        if samples.get("type") != "FeatureCollection":
            raise ValueError("GeoJSON dict must be a FeatureCollection")
        features = samples.get("features") or []
        if not features:
            raise ValueError(
                "reference_samples FeatureCollection is empty; real GPS ground-truth "
                "samples are required for accuracy assessment."
            )
        for idx, feat in enumerate(features):
            if not isinstance(feat, dict):
                raise ValueError(f"Feature at index {idx} must be a GeoJSON Feature object.")
            _validate_geojson_geometry_in_india(
                feat.get("geometry"), label=f"reference_samples[{idx}]"
            )
        return samples

    if isinstance(samples, (list, tuple)):
        if not samples:
            raise ValueError(
                "reference_samples is empty; real GPS ground-truth samples are required "
                "for accuracy assessment."
            )
        features = []
        for idx, item in enumerate(samples):
            if not isinstance(item, dict):
                raise TypeError(
                    "When converting sample records for GEE sampling, each sample must be a dict."
                )
            if item.get("type") == "Feature":
                _validate_geojson_geometry_in_india(
                    item.get("geometry"), label=f"reference_samples[{idx}]"
                )
                features.append(item)
                continue
            if "geometry" in item:
                geom = item["geometry"]
                _validate_geojson_geometry_in_india(
                    geom, label=f"reference_samples[{idx}]"
                )
                props = {k: v for k, v in item.items() if k != "geometry"}
            elif "lon" in item and "lat" in item:
                coords = _validate_lon_lat_in_india(
                    item["lon"], item["lat"], label=f"reference_samples[{idx}]"
                )
                geom = {"type": "Point", "coordinates": coords}
                props = {k: v for k, v in item.items() if k not in ("lon", "lat")}
            else:
                raise ValueError(
                    f"Sample at index {idx} must include 'geometry' or 'lon'/'lat' keys "
                    "for GEE spatial sampling."
                )
            if label_property not in props and "properties" in item:
                props = item["properties"]
            features.append({"type": "Feature", "geometry": geom, "properties": props})
        return {"type": "FeatureCollection", "features": features}

    raise TypeError(
        "samples_geojson must be a GeoJSON FeatureCollection dict or list of sample dicts."
    )


def extract_predictions_from_gee(
    samples_geojson: Any,
    year: int = 2024,
    tree_cover_threshold: int = 30,
    label_property: str = "label",
    scale: int = DEFAULT_SCALE_M,
) -> Dict[str, Any]:
    """
    Sample Hansen GFC binary forest classification (1=forest, 0=non-forest) in GEE.

    Args:
        samples_geojson: Non-empty GeoJSON FeatureCollection (or list of point dicts
            with 'lon'/'lat' or 'geometry') containing GPS reference points.
        year: Reference year in [2000, 2024] (default 2024).
        tree_cover_threshold: Minimum year-2000 canopy cover % (default 30).
        label_property: Property name holding ground-truth label on input samples.
        scale: Sampling resolution in meters (default 30 m Hansen native).

    Returns:
        Dict with yPred, yTrue (if label_property present), sampledCount, year,
        treeCoverThreshold, crs, and resolutionM.
    """
    _validate_common_params(
        year=year,
        tree_cover_threshold=tree_cover_threshold,
        label_property=label_property,
        scale=scale,
    )

    fc_dict = _to_geojson_feature_collection(samples_geojson, label_property=label_property)

    # Lazy import so pure-Python confusion matrix utilities work without ee installed
    import ee

    fc = ee.FeatureCollection(fc_dict)
    hansen = ee.Image(HANSEN_GFC)
    forest_2000 = (
        hansen.select("treecover2000")
        .gte(tree_cover_threshold)
        .And(hansen.select("datamask").eq(1))
    )

    if year == 2000:
        forest_mask = forest_2000
    else:
        lossyear = hansen.select("lossyear")
        loss_up_to = (
            hansen.select("loss")
            .eq(1)
            .And(lossyear.gt(0))
            .And(lossyear.lte(year - 2000))
        )
        forest_mask = forest_2000.And(loss_up_to.Not())
        if year >= GAIN_APPLICATION_START_YEAR:
            forest_mask = forest_mask.Or(hansen.select("gain"))

    predicted_img = forest_mask.byte().rename("predicted_label")
    sampled = predicted_img.sampleRegions(
        collection=fc,
        scale=scale,
        geometries=False,
    ).getInfo()

    sampled_features = sampled.get("features") or []
    y_pred: List[int] = []
    y_true: List[Any] = []
    has_true_labels = True

    for feat in sampled_features:
        props = feat.get("properties") or {}
        if "predicted_label" not in props:
            continue
        y_pred.append(int(props["predicted_label"]))
        if label_property in props:
            y_true.append(props[label_property])
        else:
            has_true_labels = False

    if not y_pred:
        raise ValueError(
            "GEE sampleRegions returned zero valid samples; check sample coordinates "
            "and Hansen GFC data coverage."
        )

    return {
        "yPred": y_pred,
        "yTrue": y_true if has_true_labels else None,
        "sampledCount": len(y_pred),
        "year": year,
        "treeCoverThreshold": tree_cover_threshold,
        "crs": DEFAULT_CRS,
        "resolutionM": scale,
        "dataset": HANSEN_GFC,
    }


def _extract_true_labels(
    reference_samples: Any,
    label_property: str,
) -> List[Any]:
    """Extract reference label sequence from labels list, sample dicts, or GeoJSON FC."""
    if isinstance(reference_samples, dict):
        if reference_samples.get("type") != "FeatureCollection":
            raise ValueError("GeoJSON reference_samples must be a FeatureCollection")
        features = reference_samples.get("features") or []
        if not features:
            raise ValueError(
                "reference_samples is empty; real reference samples are required."
            )
        labels: List[Any] = []
        for idx, feat in enumerate(features):
            props = feat.get("properties") or {}
            if label_property not in props:
                raise ValueError(
                    f"Feature at index {idx} is missing '{label_property}' property."
                )
            labels.append(props[label_property])
        return labels

    if isinstance(reference_samples, Iterable) and not isinstance(
        reference_samples, (str, bytes)
    ):
        items = list(reference_samples)
        if not items:
            raise ValueError(
                "reference_samples is empty; real reference samples are required."
            )
        if all(isinstance(x, dict) for x in items):
            labels = []
            for idx, item in enumerate(items):
                props = item.get("properties", item)
                if label_property not in props:
                    raise ValueError(
                        f"Sample at index {idx} is missing '{label_property}' field."
                    )
                labels.append(props[label_property])
            return labels
        return items

    raise TypeError(
        "reference_samples must be a non-empty sequence of labels, list of sample dicts, "
        "or GeoJSON FeatureCollection."
    )


def evaluate_accuracy_metrics(
    reference_samples: Any,
    predicted_labels: Optional[Sequence[Any]] = None,
    year: int = 2024,
    tree_cover_threshold: int = 30,
    label_property: str = "label",
    labels: Optional[Sequence[Any]] = None,
    scale: int = DEFAULT_SCALE_M,
) -> Dict[str, Any]:
    """
    Evaluate classification accuracy against real reference samples.

    If `predicted_labels` is provided, metrics are computed locally in pure Python.
    If `predicted_labels` is None and `reference_samples` contains spatial point samples
    (GeoJSON FeatureCollection or list of dicts with geometry/lon/lat), GEE is queried
    via `extract_predictions_from_gee`.

    Args:
        reference_samples: Non-empty sequence of reference labels, list of sample dicts,
            or GeoJSON FeatureCollection.
        predicted_labels: Optional sequence of predicted labels matching reference_samples.
        year: Hansen GFC reference year when sampling from GEE (default 2024).
        tree_cover_threshold: Canopy cover % threshold when sampling from GEE (default 30).
        label_property: Property/key containing ground-truth label in dict/GeoJSON inputs.
        labels: Optional explicit class label order for the confusion matrix.
        scale: GEE sampling scale in meters (default 30 m).

    Returns:
        Dict with overallAccuracy, producersAccuracy, usersAccuracy, kappa,
        confusionMatrix, sampleCount, meetsTarget, crs, resolutionM, and metadata.

    Raises:
        ValueError: Explicitly raised if reference_samples is empty or lacks predictions.
    """
    _validate_common_params(
        year=year,
        tree_cover_threshold=tree_cover_threshold,
        label_property=label_property,
        scale=scale,
    )
    if reference_samples is None:
        raise ValueError(
            "reference_samples cannot be None or empty; real ground-truth samples "
            "are required for accuracy assessment."
        )

    y_true = _extract_true_labels(reference_samples, label_property=label_property)
    if not y_true:
        raise ValueError(
            "reference_samples is empty; real ground-truth samples are required."
        )

    if predicted_labels is not None:
        if isinstance(reference_samples, dict):
            _to_geojson_feature_collection(reference_samples, label_property=label_property)
        elif isinstance(reference_samples, (list, tuple)) and all(
            isinstance(x, dict) and ("geometry" in x or ("lon" in x and "lat" in x))
            for x in reference_samples
        ):
            _to_geojson_feature_collection(reference_samples, label_property=label_property)
        y_pred = list(predicted_labels)
        source = "local_predictions"
    else:
        if not isinstance(reference_samples, dict) and not (
            isinstance(reference_samples, (list, tuple))
            and all(isinstance(x, dict) for x in reference_samples)
        ):
            raise ValueError(
                "predicted_labels must be provided when reference_samples is a plain "
                "label sequence without spatial coordinates."
            )
        sampled = extract_predictions_from_gee(
            samples_geojson=reference_samples,
            year=year,
            tree_cover_threshold=tree_cover_threshold,
            label_property=label_property,
            scale=scale,
        )
        y_pred = sampled["yPred"]
        if sampled["yTrue"] is not None:
            y_true = sampled["yTrue"]
        source = "gee_hansen_sampleRegions"

    metrics = compute_confusion_matrix(y_true=y_true, y_pred=y_pred, labels=labels)
    metrics.update(
        {
            "predictionSource": source,
            "year": year,
            "treeCoverThreshold": tree_cover_threshold,
            "crs": DEFAULT_CRS,
            "resolutionM": scale,
            "dataset": HANSEN_GFC,
        }
    )
    return metrics

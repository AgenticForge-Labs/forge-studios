from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .contracts import AssetRecord, EpisodePackage


def discover_asset_sources(package_path: str | Path) -> tuple[Path | None, Path | None]:
    """Discover the sibling Forge Born manifest and Forge Assets root."""
    package = Path(package_path).expanduser().resolve()
    for forge_born in package.parents:
        manifest = forge_born / 'assets' / 'forge-born.yaml'
        asset_root = forge_born.parent / 'forge-assets'
        if manifest.is_file() and asset_root.is_dir():
            return manifest, asset_root
    return None, None


def bind_missing_references(package: EpisodePackage, *, manifest_path: str | Path, asset_root: str | Path) -> list[AssetRecord]:
    """Bind missing records and unresolved reference URIs from the stable manifest."""
    records = manifest_asset_records(manifest_path)
    referenced = {asset_id for shot in package.shots for asset_id in shot.reference_asset_ids}
    existing = {asset.asset_id: asset for asset in package.assets}
    bound: list[AssetRecord] = []
    root = Path(asset_root).expanduser().resolve()
    for asset_id in sorted(referenced):
        asset = existing.get(asset_id)
        # Canonical records may already exist with an asset:// logical URI.
        # Resolve their transport path using the same authoritative manifest
        # rather than sending an unresolved URI into a paid provider request.
        if asset is not None and asset.uri and Path(asset.uri).is_file():
            continue
        record = records.get(asset_id)
        if record is None:
            if asset is None:
                continue  # Unresolved IDs are caught by continuity validation.
            # Do not silently erase externally resolvable references when
            # this manifest has no matching record.
            continue
        storage_key = record.get('storage_key')
        if not isinstance(storage_key, str):
            raise TypeError(f'asset manifest record {asset_id!r} has no storage_key')
        key = Path(storage_key)
        if key.is_absolute() or '..' in key.parts:
            raise ValueError(f'unsafe asset storage_key for {asset_id!r}: {storage_key!r}')
        local_path = (root / key).resolve()
        if not local_path.is_relative_to(root):
            raise ValueError(f'asset {asset_id!r} storage key escapes the asset root: {storage_key!r}')
        if not local_path.is_file():
            raise FileNotFoundError(f'asset {asset_id!r} resolves to missing file: {local_path}')
        if asset is not None:
            asset.uri = str(local_path)
            bound.append(asset)
            continue
        values = dict(record)
        values['uri'] = str(local_path)
        values.setdefault('metadata', {})
        values['metadata'] = {**values['metadata'], 'manifest_path': str(Path(manifest_path).resolve()), 'storage_key': storage_key}
        asset = AssetRecord.model_validate(values)
        package.assets.append(asset)
        existing[asset_id] = asset
        bound.append(asset)
    return bound


def _source_path(uri: str, *, package_dir: Path) -> Path | None:
    """Never fetch arbitrary URLs; resolve only local file and manifest-backed media."""
    if uri.startswith(("https://", "http://", "asset://", "data:")):
        return None
    if uri.startswith("file://"):
        from urllib.parse import unquote
        parts = urlsplit(uri)
        if parts.netloc not in ("", "localhost"):
            return None
        return Path(unquote(parts.path))
    if "://" in uri:
        return None
    path = Path(uri).expanduser()
    return path if path.is_absolute() else package_dir / path


def resolve_local_media(asset: AssetRecord, package_dir: Path, asset_root: Path | None, storage_keys: dict[str, str]) -> Path | None:
    candidate = _source_path(asset.uri, package_dir=package_dir)
    if candidate is not None and candidate.is_file():
        return candidate.resolve()
    if asset_root is not None and (asset.storage_key or storage_keys.get(asset.asset_id)):
        key = Path(asset.storage_key or storage_keys[asset.asset_id])
        if key.is_absolute() or ".." in key.parts:
            return None
        candidate = (asset_root / key).resolve()
        if candidate.is_relative_to(asset_root.resolve()) and candidate.is_file():
            return candidate
    return None


def manifest_asset_records(manifest_path: str | Path) -> dict[str, dict[str, Any]]:
    try:
        import yaml
    except ImportError as exc:
        raise RuntimeError('Install Forge Studios with YAML support to resolve asset manifests') from exc

    raw = yaml.safe_load(Path(manifest_path).expanduser().read_text())
    if not isinstance(raw, dict) or raw.get("kind") != "asset_manifest":
        raise ValueError(f"asset manifest must have kind=asset_manifest: {manifest_path}")
    return {str(item["asset_id"]): item for item in raw.get("assets", [])
            if isinstance(item, dict) and item.get("asset_id")}


def manifest_storage_keys(manifest_path: str | Path) -> dict[str, str]:
    return {asset_id: str(item["storage_key"])
            for asset_id, item in manifest_asset_records(manifest_path).items()
            if "storage_key" in item}

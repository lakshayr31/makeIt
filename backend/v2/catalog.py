import config
import designer
from v2.schema import Catalog, CatalogItem


def kit_catalog() -> Catalog:
    # Brand library writes should be visible on the next request.
    kinds = ("backgrounds", "blooms", "logos", "illustrations", "product_ui", "charms")
    items = {
        kind: [
            CatalogItem(
                id=entry["id"],
                name=entry.get("name") or entry["id"],
                url=entry["url"],
                colours=entry["variants"] if kind in ("blooms", "charms") else None,
            )
            for entry in designer.load(f"{kind}.json")
        ]
        for kind in kinds
    }
    references = [
        CatalogItem(id=path.stem, name=f"Xero ad {index}", url=f"/assets/references/{path.name}")
        for index, path in enumerate(sorted((config.ASSETS_DIR / "references").glob("*.png")), 1)
    ]
    return Catalog(**items, references=references)

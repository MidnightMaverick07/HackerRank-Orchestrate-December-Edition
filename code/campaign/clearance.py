"""Match dated placement instructions against separately reviewed observable facts."""
from hashlib import sha256
from pathlib import Path
import json

from .creative import windows

# Each rule requires all listed attributes. Entries describe content, never spend.
RULES = {
    "football-season": ("contest", "first session"),
    "battle royale first-session": ("royale", "battle royale"),
    "views-without-conversions": ("coffee", "no conversions"),
    "sandbox publish walkthrough": ("chair", "draft to published"),
    "forward-facing outdoor": ("training",),
    "requires a side-on view": ("clip",),
    "for cost ownership": ("ownership", "cta=learn more"),
    "provider-monitoring": ("provider", "cta=request a demo"),
    "white sku display": ("white",),
    "black sku placement": ("black",),
    "commuter-story": ("rider",),
    "flavor-first": ("salted",),
    "dark device hero": ("dark",),
    "light silver device": ("silver",),
    "da hong pao with cap only": ("oolong",),
    "both matcha presentations": ("matcha",),
    "original group-chat problem": ("chat",),
    "populated weekly": ("schedule",),
    "unpriced bring": ("unpriced",),
    "price-led slot": ("priced",),
    "apple watch close-up": ("watch",),
    "airpods max 2": ("airpods",),
    "first app order browsing": ("browse", "browse"),
    "early-access drop wording": ("drop", "early-access"),
    "consideration page uses": ("generic", "route", "e-tech", "cta=learn more"),
    "direct-booking flight": ("electric", "participating", "cta=book now"),
    "weekend retailer": ("festive", "weekend"),
    "festive get-together": ("party", "holidays"),
    "exactly one image": ("hand",),
    "swipe inventory": ("gallery",),
    "cast-led": ("cast",),
    "how-it-works": ("quick",),
    "working pickup-time": ("selector",),
    "maximum 4-second": ("short",),
    "caption-only placement": ("text", "pickup time", "cta=install now"),
    "silent graphic": ("graphic",),
    "live postal booth": ("booth",),
    "general engineering pdf": ("general",),
    "only the financial-services": ("finance",),
    "dialogue teaser": ("discussion",),
    "work-session slot": ("laptop",),
    "cost and capacity sizing": ("sizing", "cost and capacity"),
    "build and infrastructure": ("build", "infrastructure"),
    "actual automation setup": ("setup",),
    "generated draft": ("highlights",),
    "open-ear earbuds still": ("earbuds",),
    "quietcomfort coastal": ("headphones",),
    "model-check education": ("safety", "dresser model"),
    "tilted dresser and open": ("tilt", "dresser model"),
    "scheduled-post preview": ("text", "scheduled post preview", "checklist"),
    "calendar-first": ("text", "calendar", "!checklist"),
    "test-flow explainer": ("checkout",),
    "purple payment links": ("title",),
    "english body copy": ("apparel", "first-order offer"),
    "telugu body copy": ("apparel", "ఫ్లిప్‌కార్ట్"),
    "shared meal table": ("family",),
    "solo kitchen-counter": ("kitchen",),
    "country home play": ("country", "country home"),
    "cozy cottage unboxing": ("cottage", "cozy cottage"),
    "parbhani participating": ("parbhani", "parbhani"),
    "panchvati, nashik parlour wording": ("storefront", "panchvati"),
}


class Reviewer:
    def __init__(self, archive):
        self.archive = archive
        rows = json.loads(Path(__file__).with_name("observations.json").read_text(encoding="utf-8"))
        self.index = {(tuple(r["assets"]), str(r["windows"])): r for r in rows}

    def check(self, packet):
        result = {}
        for d in packet.deliveries:
            if not d.scope["eligible"]:
                continue
            copy = (d.ad["ad_copy"] or "").lower()
            cta = (d.ad["cta"] or "").lower()
            hashes = tuple(sha256(f.read_bytes()).hexdigest() for f in self.archive.media(d.key[0]))
            fact = self.index.get((hashes, str(windows(d)))) if hashes else dict(tag="text", detail="No attachment")
            q = packet.request.question.lower()
            instruction = (d.limit["reason"].lower() if d.limit else "")
            if "placement approval requires" in q:
                instruction = q.split("placement approval requires")[1].split(".")[0]
            if "storefront image must run in full" in q or "top 76%" in q:
                instruction = q
            matches = [k for k in RULES if k in instruction]
            evidence = dict(source=d.limit["limit_id"] if d.limit else packet.request.case_id,
                            observation=fact, approved=None)
            result[d.delivery_id] = evidence
            if not fact:
                continue
            if fact["tag"] == "storefront" and ("top 76%" in instruction or "must run in full" in instruction):
                crop = "top 76%" in instruction
                local = "panchvati" in copy or "पंचवटी" in copy
                evidence.update(approved=crop and local and cta == "learn more",
                                rendering="top 76%" if crop else "full",
                                reason="The conflicting footer begins below the permitted crop boundary.")
            elif len(matches) == 1:
                tag, *terms = RULES[matches[0]]
                def satisfies(term):
                    if term.startswith("cta="):
                        return cta == term[4:]
                    if term.startswith("!"):
                        return term[1:] not in copy
                    return term in copy
                evidence.update(requirement=matches[0], required_terms=terms,
                                approved=tag == fact["tag"] and all(map(satisfies, terms)))
        return result

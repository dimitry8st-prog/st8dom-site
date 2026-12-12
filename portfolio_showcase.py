"""Public catalog presentation. Internal development metadata never reaches the template."""

from cases import get_case
from portal_content import PROJECTS
from project_demos import project_demo_slug, demo_url


def catalog_with_showcases():
    cards = []
    for project in PROJECTS:
        slug = project_demo_slug(project)
        case = get_case(slug)
        if not case:
            raise ValueError(f"Catalog case missing: {slug}")
        video = case.get("showcase_video") or case.get("video") or project.get("video")
        embedded = bool(case.get("showcase_video") and video != case.get("video"))
        poster = case.get("video_poster") or project.get("poster")
        cards.append({
            **{key: project[key] for key in ("name", "summary", "group", "areas")},
            "case_slug": slug,
            "demo_url": case.get("demo_url") or demo_url(slug),
            "image": case["image"],
            "image_alt": case["image_alt"],
            "tech": case["tech"][:5],
            "video": video,
            "poster_image": case["image"] if embedded or not poster else None,
            "poster": poster,
            "video_captions": case.get("showcase_captions") or case.get("video_captions"),
            "media_version": case.get("media_version"),
            "clean_voice": None if embedded or not video else case.get("video_voice") or video.rsplit(".", 1)[0] + "-voice-only.mp3",
        })
    return cards

import requests

from hwgdreqs.gdbrowser import _rate_state, _star_count


EXPECTED_LEVELS = {
    "119544028": {"feature_score": True, "epic_rating": 0, "rate_state": "featured"},
    "154160247": {"feature_score": True, "epic_rating": 1, "rate_state": "epic"},
}
DATABASE_URL = "https://www.boomlings.com/database/getGJLevels21.php"


def parse_level_response(text):
    level_record = text.split("#", 1)[0].split("|", 1)[0]
    fields = level_record.split(":")
    return dict(zip(fields[::2], fields[1::2]))


def main():
    rating_cases = (
        ({"18": "0", "42": "3"}, None),
        ({"18": "5"}, "star"),
        ({"18": "5", "19": "1"}, "featured"),
        ({"18": "5", "42": "1"}, "epic"),
        ({"18": "5", "42": "2"}, "legendary"),
        ({"18": "5", "42": "3"}, "mythic"),
    )
    for level, expected_state in rating_cases:
        assert _rate_state(level) == expected_state
    assert _star_count({"18": "0"}) is None
    assert _star_count({"18": "5"}) == 5

    for level_id, expected in EXPECTED_LEVELS.items():
        response = requests.post(
            DATABASE_URL,
            data={
                "secret": "Wmfd2893gb7",
                "gameVersion": 22,
                "binaryVersion": 51,
                "gdw": 0,
                "type": 0,
                "str": level_id,
                "page": 0,
                "total": 0,
                "uncompleted": 0,
                "onlyCompleted": 0,
                "featured": 0,
                "original": 0,
                "twoPlayer": 0,
                "coins": 0,
                "epic": 0,
                "demonFilter": -1,
                "star": 0,
                "noStar": 0,
                "len": -1,
            },
            headers={"User-Agent": ""},
            timeout=10,
        )
        response.raise_for_status()
        level = parse_level_response(response.text)
        if level.get("1") != level_id:
            raise AssertionError(f"Level {level_id} was not returned by the API")

        star_count = _star_count(level)
        feature_score = int(level.get("19") or 0)
        epic_rating = int(level.get("42") or 0)
        assert (feature_score > 0) is expected["feature_score"], (
            f"Level {level_id} feature status did not match"
        )
        assert epic_rating == expected["epic_rating"], (
            f"Level {level_id} epic rating did not match"
        )
        rate_state = _rate_state(level)
        assert rate_state == expected["rate_state"], (
            f"Level {level_id} rate state did not match"
        )

        print(
            f"{level_id}: star-count={star_count}, "
            f"rate-state={rate_state}, "
            f"feature-score={feature_score}, epic-rating={epic_rating}"
        )


if __name__ == "__main__":
    main()

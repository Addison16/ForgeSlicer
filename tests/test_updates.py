import unittest

from app.updates import number, release


class StableFeed(unittest.TestCase):
    def test_official_linux_artifact_only(self):
        name = "OrcaSlicer_Linux_AppImage_Ubuntu2404_V2.5.10.AppImage"
        asset = dict(
            name=name,
            state="uploaded",
            digest="sha256:" + "a" * 64,
            browser_download_url="https://github.com/OrcaSlicer/OrcaSlicer/releases/download/v2.5.10/"
            + name,
        )
        data = dict(tag_name="v2.5.10", prerelease=False, draft=False, assets=[asset])
        self.assertEqual(release(data), ("2.5.10", "a" * 64))
        self.assertGreater(number("2.5.10"), number("2.5.9"))
        for change in (
            dict(prerelease=True),
            dict(draft=True),
            dict(tag_name="nightly"),
            dict(assets=[]),
            dict(assets=[asset, asset]),
            dict(assets=[dict(asset, digest=None)]),
            dict(assets=[dict(asset, browser_download_url="https://other.invalid/file")]),
        ):
            with self.assertRaises(ValueError):
                release({**data, **change})

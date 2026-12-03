import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IMAGE = "crosscheck-crew:0.14.0-1"


def services(text):
    """Map each service name under the top-level `services:` key to its lines.
    A small reader for this one file, because the standard library has no YAML parser."""
    found = {}
    in_services = False
    current = None
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            in_services = line.rstrip() == "services:"
            current = None
            continue
        if not in_services:
            continue
        if line.startswith("  ") and not line.startswith("   "):
            current = line.strip().rstrip(":")
            found[current] = []
        elif current is not None:
            found[current].append(line.strip())
    return found


class ComposeTest(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "compose.yaml"), encoding="utf-8") as fh:
            self.text = fh.read()
        self.services = services(self.text)

    def test_no_crew_service_or_volume(self):
        self.assertNotIn("crew", self.services)
        self.assertNotIn("crew-home", self.text)
        self.assertNotIn("kirocrew-seccomp", self.text)

    def test_dev_carries_the_image_build(self):
        dev = self.services.get("dev")
        self.assertIsNotNone(dev)
        self.assertIn("build:", dev)
        self.assertIn("context: container", dev)
        self.assertIn("image: " + IMAGE, dev)

    def test_dev_has_no_home_volume_and_no_socket(self):
        dev = self.services["dev"]
        self.assertIn(".:/work/crosscheck", "\n".join(dev))
        self.assertNotIn("docker.sock", self.text)
        self.assertNotIn("\nvolumes:", self.text)

    def test_gate_uses_the_same_image_tag(self):
        with open(os.path.join(ROOT, "local-ci", "gate.sh"), encoding="utf-8") as fh:
            self.assertIn('image="%s"' % IMAGE, fh.read())


if __name__ == "__main__":
    unittest.main()

import unittest

from pread.display_title import display_title


class DisplayTitleTests(unittest.TestCase):
    def test_render_arxiv_title_notation(self):
        cases = (
            ("DiffER$^2$: Diffusion Ensembles", "DiffER²: Diffusion Ensembles"),
            ("Sol$^{3}$ and InterGenEHR$^+$", "Sol³ and InterGenEHR⁺"),
            (r"Regret $d^{3/2}\sqrt{n}$", "Regret d³⁄²√n"),
            (r"Towards 360$^\circ$ and $\infty$", "Towards 360° and ∞"),
            (r"Only 1\% Poisoning and \(\lambda_2\)", "Only 1% Poisoning and λ₂"),
            ("Mixed--Precision GPU--NPU -- A Study", "Mixed–Precision GPU–NPU — A Study"),
        )
        for original, expected in cases:
            with self.subTest(original=original):
                self.assertEqual(display_title(original), expected)

    def test_repair_encoding_and_preserve_ambiguous_content(self):
        self.assertEqual(display_title("FranÃ§ais &amp; Espa&ntilde;ol"), "Français & Español")
        title = r"Costs $5 and $10, --flag, $\unknown{x}$ &madeup;"
        self.assertEqual(display_title(title), title)

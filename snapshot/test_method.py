"""Offline checks for the normalization and alignment boundaries used as evidence."""
import unittest
from compare_hadith import arabic_signature, comparison_text, similarity_percentage


class MethodChecks(unittest.TestCase):
    def test_english_typography_normalizes(self):
        self.assertEqual(similarity_percentage('ＦＡＩＴＨ\n  and deeds', 'faith and DEEDS'), 100)

    def test_meaningful_wording_is_not_erased(self):
        self.assertLess(similarity_percentage('Before creation', 'After creation'), 100)

    def test_missing_translation_is_not_a_score(self):
        with self.assertRaises(ValueError):
            similarity_percentage('', 'A narration')

    def test_duplicate_combined_record_does_not_lower_score(self):
        members = [{'id': 'a', 'text_en': 'One shared narration.'},
                   {'id': 'b', 'text_en': 'One shared narration.'}]
        self.assertEqual(similarity_percentage(comparison_text(members), 'One shared narration.'), 100)
        self.assertEqual(len(members), 2)

    def test_distinct_variant_in_combined_group_is_retained(self):
        members = [{'text_en': 'A narration.'}, {'text_en': 'A distinct variant.'}]
        self.assertIn('A distinct variant.', comparison_text(members))

    def test_explicit_arabic_metadata_can_differ(self):
        dar = '1 - (8) حَدَّثَنَا مُحَمَّدٌ قَالَ ٱللَّهُ [لقمان: 34]\n\nبَابٌ: الْإِيمَانُ'
        self.assertEqual(arabic_signature(dar), arabic_signature('حدثنا محمد قال الله'))

    def test_transmitter_identity_is_preserved(self):
        self.assertNotEqual(arabic_signature('حدثنا محمد قال الإيمان'),
                            arabic_signature('حدثنا أحمد قال الإيمان'))

    def test_inline_words_are_not_treated_as_headings(self):
        self.assertIn('باب', arabic_signature('قال هذا باب العلم'))


if __name__ == '__main__':
    unittest.main()

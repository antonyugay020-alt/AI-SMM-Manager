"""rc18: a raw line break inside a JSON string from Claude (owner rc17 run, 24.12.2026)."""
import json
import unittest

import ollama_resilience as r
from ollama_resilience import StructuredResponseError


class RawControlCharacters(unittest.TestCase):
    def decode(self, content):
        result = {'message': {'role': 'assistant', 'content': content}}
        return r._decode_response_contract(result, {}, 'создание порученного материала', require_json=True)

    def test_raw_newline_in_string_is_accepted_unchanged(self):
        raw = '{"result": "| Кадр | План |\n| 1 | Общий |\tтаб"}'
        with self.assertRaises(ValueError):
            json.loads(raw)
        decoded, _ = self.decode(raw)
        value = json.loads(decoded['message']['content'])
        self.assertEqual(value['result'], '| Кадр | План |\n| 1 | Общий |\tтаб')

    def test_valid_json_text_is_kept_byte_for_byte(self):
        raw = '{"result": "строка\\nвторая"}'
        decoded, _ = self.decode(raw)
        self.assertEqual(decoded['message']['content'], raw)

    def test_broken_json_is_still_an_error(self):
        with self.assertRaises(StructuredResponseError):
            self.decode('{"result": "обрыв')


if __name__ == '__main__':
    unittest.main()

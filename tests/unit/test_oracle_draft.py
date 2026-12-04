"""Passive draft decoding follows the public serializer, including UTF-16 astral pairs."""
import base64
import json

import pytest

from jobagent.tools import oracle_draft as D


def encoded(text):
    units = text.encode('utf-16-le', 'surrogatepass')
    code_units = ''.join(chr(int.from_bytes(units[n:n+2], 'little')) for n in range(0, len(units), 2))
    return base64.b64encode(code_units.encode('utf-8', 'surrogatepass')).decode('ascii')


@pytest.mark.parametrize('name', ['Synthetic School', 'École supérieure', 'Synthetic School 🚀'])
def test_the_public_serializer_round_trip_including_astral_characters(name):
    obj = {'candidate': {'education': [{'school': name}], 'unknown': D.UNDEFINED},
           'application': {}, 'removedProfileItemsMap': {}}
    assert D.decode_content(encoded(json.dumps(obj, ensure_ascii=False))) == obj


@pytest.mark.parametrize('content,code', [(None,'content_type'), ('','content_type'), ('not base64','content_base64'),
    ('YWJj\n','content_base64'), ('data:YWJj','content_base64'), ('YR==','content_base64'),
    (base64.b64encode(b'\xff').decode(),'content_unicode')])
def test_invalid_encoding_never_enters_another_decoding_strategy(content,code):
    with pytest.raises(D.DraftError, match='^'+code+'$'):
        D.decode_content(content)


@pytest.mark.parametrize('text,code', [
    ('PRIVATE_SENTINEL','content_json'), ('{"candidate":{},"candidate":{}}','content_json'),
    ('{"candidate":NaN}','content_json'), ('[]','content_shape'),
    ('{"candidate":{},"application":{},"removedProfileItemsMap":{},"extra":{}}','content_shape'),
    ('{"candidate":null,"application":{},"removedProfileItemsMap":{}}','content_shape'),
    ('{"candidate":{},"application":{}}','content_shape'),
])
def test_invalid_json_or_a_different_schema_retains_no_body_in_the_exception(text,code):
    with pytest.raises(D.DraftError) as caught:
        D.decode_content(encoded(text))
    assert str(caught.value)==code and caught.value.__cause__ is None and caught.value.__context__ is None
    assert 'PRIVATE_SENTINEL' not in str(caught.value)


def test_a_lone_surrogate_is_not_silently_replaced():
    with pytest.raises(D.DraftError, match='^content_unicode$'):
        D.decode_content(encoded('\ud800'))


def test_content_is_bounded_before_decoding():
    with pytest.raises(D.DraftError, match='^content_too_large$'):
        D.decode_content('A' * (((D.MAX_DECODED_BYTES+2)//3)*4+4))

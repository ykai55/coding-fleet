import unittest
from fastapi import HTTPException

from gateway.facade import release_payload


class V2CredentialsTest(unittest.TestCase):
    def test_native_provider_credentials_are_not_accepted_as_public_config(self):
        release = {'id': 'v2', 'config': {'providers': {'company': {
            'settings': {'apiKey': 'secret-canary'}}}}, 'rules': {}, 'skills': {}}
        with self.assertRaises(HTTPException) as error:
            release_payload(release)
        self.assertEqual(error.exception.status_code, 422)
        self.assertNotIn('secret-canary', str(error.exception.detail))
        release['config']['providers']['company']['settings']['apiKey'] = '{env:COMPANY_API_KEY}'
        release_payload(release)

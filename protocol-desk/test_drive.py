import tempfile,unittest
from unittest.mock import Mock,patch
from urllib.error import HTTPError
from pathlib import Path
from drive_auth import DriveToken,ABOUT

class DriveTests(unittest.TestCase):
    def test_expired(self):
        api=Mock(side_effect=HTTPError(ABOUT,401,'invalid',{},None))
        with self.assertRaisesRegex(ValueError,'401'):DriveToken(api).request(ABOUT,'expired')
        api.assert_called_once()
    def test_no_token(self):
        api=Mock()
        with self.assertRaisesRegex(ValueError,'Access Token'):DriveToken(api).request(ABOUT)
        api.assert_not_called()
    def test_manual(self):
        api=Mock(return_value={'user':{}})
        DriveToken(api).request(ABOUT,'temporary')
        self.assertEqual(api.call_args.args[1]['Authorization'],'Bearer temporary')

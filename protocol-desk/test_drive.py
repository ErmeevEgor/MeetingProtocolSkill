import base64,hashlib,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import urlsplit, parse_qs
from urllib.request import build_opener,ProxyHandler
from urllib.error import HTTPError
from drive_auth import DriveLogin,ABOUT,TOKEN

class DriveTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'test.dpapi'
        self.api=Mock()
        self.client={'installed':{'client_id':'123-abc.apps.googleusercontent.com','client_secret':'test-only'}}
        self.auth=DriveLogin(self.path,base64mock,self.api)
        self.request=build_opener(ProxyHandler({})).open

    def test_login(self):
        self.api.side_effect=[dict(access_token='access',expires_in=3600,refresh_token='refresh'),dict(user=dict(emailAddress='demo@example.org'))]
        url=self.auth.begin(self.client,False)
        q=parse_qs(urlsplit(url).query)
        self.assertNotIn('client_secret',q)
        callback=q['redirect_uri'][0]
        with self.assertRaises(HTTPError) as failed:self.request(callback+'/?state=wrong&code=1')
        self.assertEqual(failed.exception.code,403)
        self.api.assert_not_called()
        with self.request(callback+'/?state='+q['state'][0]+'&code=1') as r:self.assertEqual(r.status,200)
        fields=parse_qs(self.api.call_args_list[0].args[2].decode())
        challenge=base64.urlsafe_b64encode(hashlib.sha256(fields['code_verifier'][0].encode()).digest()).decode().rstrip('=')
        self.assertEqual(challenge,q['code_challenge'][0])
        self.assertEqual(self.auth.info()['account'],'demo@example.org')
        self.assertFalse(self.path.exists())
        self.assertNotIn('refresh',str(self.auth.info()))
        self.auth.forget()
        self.assertFalse(self.auth.session)

    def test_restart_expiry_and_401(self):
        data=dict(client_id='id',client_secret='test',refresh_token='r',account='test')
        self.auth.store(data,True)
        auth=DriveLogin(self.path,base64mock,self.api)
        self.assertTrue(auth.info()['persistent'])
        self.api.side_effect=[dict(access_token='new1',expires_in=3600),HTTPError(ABOUT,401,'invalid',{},None),dict(access_token='new2',expires_in=3600),{'id':'saved'}]
        self.assertEqual(auth.request(ABOUT,'old',b'upload'),{'id':'saved'})
        calls=self.api.call_args_list
        self.assertEqual([x.args[0] for x in calls],[TOKEN,ABOUT,TOKEN,ABOUT])
        self.assertEqual(calls[1].args[2],calls[3].args[2])
        self.assertEqual(calls[3].args[1]['Authorization'],'Bearer new2')
        auth.forget()
        self.assertFalse(self.path.exists())

    def test_forbidden_no_retry(self):
        self.api.side_effect=HTTPError(ABOUT,403,'denied',{},None)
        with self.assertRaisesRegex(ValueError,'403'):self.auth.request(ABOUT,'manual')
        self.assertEqual(self.api.call_count,1)

    def test_manual_expired(self):
        self.api.side_effect=HTTPError(ABOUT,401,'expired',{},None)
        with self.assertRaisesRegex(ValueError,'401'):self.auth.request(ABOUT,'manual')
        self.assertEqual(self.api.call_count,1)

def base64mock(data,decrypt=False):
    return base64.b64decode(data) if decrypt else base64.b64encode(data)

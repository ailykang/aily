import unittest
import ext_api
from test_ext_api import ExternalApiAndMentionTests
class Receipt(ExternalApiAndMentionTests):
 def test_external_mention_not_local(self):
  code,data=self._post('/api/ext/rooms/'+self.room_id+'/messages',{'content':'@dot synthetic status only'})
  self.assertEqual(code,201)
  self.assertFalse(data['triggered']);self.assertFalse(data['local_triggered'])
  self.assertEqual(data['local_targets'],[])
  self.assertEqual(data['external_mentions'][0]['target'],'dot')
  self.assertFalse(data['external_mentions'][0]['delivery_verified'])
 def test_helper(self):
  self.assertEqual(ext_api.external_mention_status('ordinary text','pickle'),[])
  self.assertEqual(ext_api.external_mention_status('a@dot.com @dot @dot','pickle')[0]['target'],'dot')
if __name__=='__main__':unittest.main()

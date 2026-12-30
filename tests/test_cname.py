"""Offline tests: API v2 client, validation and fail-closed CNAME management."""
from dataclasses import replace
from copy import deepcopy
from unittest import TestCase, IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock

from custom_components.ydns.api import ApiError, DnsClient, Zone, Record, cname_payload, owner_name, retry_seconds
from custom_components.ydns.manager import CnameManager

ZONE = Zone("zone-1", "domain.de", "owner", "primary")
PROVIDER = Record("isp-1", "mail", "CNAME", 300, "mail.provider.net.", 1, False)
A_RECORD = Record("a-1", "@", "A", 300, "8.8.8.8", 1, False)
HOST = Record("host-1", "router", "CNAME", 300, "provider.net.", 1, False, "host-id")


def record_dict(record):
    return record.__dict__.copy()


class FakeStore:
    def __init__(self):
        self.data = None
        self.fail = False

    async def async_load(self):
        return deepcopy(self.data)

    async def async_save(self, data):
        if self.fail:
            raise OSError
        self.data = deepcopy(data)


class FakeApi:
    def __init__(self):
        self.zone = ZONE
        self.items = [PROVIDER, A_RECORD, HOST]
        self.writes = []
        self.counter = 0

    async def zones(self):
        return [self.zone]

    async def records(self, zone):
        return self.items.copy()

    async def create(self, zone, payload):
        self.counter += 1
        self.writes.append(("POST", zone, payload.copy()))
        r = Record(f"new-{self.counter}", payload["name"], payload["type"],
                   payload["ttl"], payload["content"], self.counter + 10, False)
        self.items.append(r)
        return r

    async def replace(self, zone, record, payload):
        self.writes.append(("PUT", zone, record, payload.copy()))
        self.counter += 1
        r = Record(record, payload["name"], payload["type"], payload["ttl"],
                   payload["content"], self.counter + 10, False)
        self.items = [r if x.id == record else x for x in self.items]
        return r

    async def delete(self, zone, record):
        self.writes.append(("DELETE", zone, record))
        self.items = [r for r in self.items if r.id != record]


class ValidationTests(TestCase):
    def test_normalize(self):
        self.assertEqual(cname_payload("domain.de", " Git ", "DOMAIN.DE", 300),
             {"name":"git.domain.de.", "type":"CNAME", "ttl":300,"content":"domain.de."})
        self.assertEqual(owner_name("git.lab","domain.de"),"git.lab.domain.de")
        self.assertEqual(owner_name("git.domain.de.","domain.de"),"git.domain.de")
        self.assertEqual(owner_name("büro","domain.de"),"xn--bro-hoa.domain.de")
        self.assertEqual(owner_name("_acme-challenge","domain.de"),"_acme-challenge.domain.de")

    def test_bad_values(self):
        for name,target,ttl,code in [
            ("@","domain.de",300,"apex_forbidden"),
            ("domain.de.","other.de",300,"apex_forbidden"),
            ("git.other.de.","domain.de",300,"outside_zone"),
            ("git","git.domain.de",300,"cname_loop"),
            ("git","https://domain.de",300,"invalid_target"),
            ("git","8.8.8.8",300,"invalid_target"),
            ("git","domain.de",-1,"invalid_ttl"),
            ("git","domain.de",0.5,"invalid_ttl"),
            ("bad name","domain.de",300,"invalid_name"),
        ]:
            with self.subTest(name=name,target=target,ttl=ttl):
                with self.assertRaisesRegex(ValueError,code):
                    cname_payload("domain.de",name,target,ttl)


class ClientTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.session = MagicMock()
        self.response = self.session.request.return_value.__aenter__.return_value
        self.response.headers = {}
        self.client = DnsClient(self.session,"secret")

    def reply(self,status,data=None):
        self.response.status = status
        self.response.json = AsyncMock(return_value=data)

    async def test_list_arrays(self):
        self.reply(200,[ZONE.__dict__])
        self.assertEqual(await self.client.zones(),[ZONE])
        self.assertEqual(self.session.request.call_args.args,
                         ("GET","https://ydns.io/api/v2/zones"))
        self.reply(200,[record_dict(PROVIDER)])
        self.assertEqual(await self.client.records(ZONE.id),[PROVIDER])
        self.assertEqual(self.session.request.call_args.args,
                         ("GET","https://ydns.io/api/v2/zones/zone-1/records"))

    async def test_crud_methods(self):
        payload = cname_payload(ZONE.name,"git","domain.de",300)
        r = Record("new",payload["name"],"CNAME",300,payload["content"],1,False)
        self.reply(201,record_dict(r))
        self.assertEqual(await self.client.create(ZONE.id,payload),r)
        self.assertEqual(self.session.request.call_args.args,
                         ("POST","https://ydns.io/api/v2/zones/zone-1/records"))
        kwargs = self.session.request.call_args.kwargs
        self.assertEqual(kwargs["json"],payload)
        self.assertEqual(kwargs["headers"]["Authorization"],"Bearer secret")
        self.assertFalse(kwargs["allow_redirects"])
        self.reply(200,record_dict(r))
        await self.client.replace(ZONE.id,r.id,payload)
        self.assertEqual(self.session.request.call_args.args,
                         ("PUT","https://ydns.io/api/v2/zones/zone-1/records/new"))
        self.reply(204)
        await self.client.delete(ZONE.id,r.id)
        self.assertEqual(self.session.request.call_args.args,
                         ("DELETE","https://ydns.io/api/v2/zones/zone-1/records/new"))
        self.response.json.assert_not_awaited()

    async def test_error_mapping(self):
        for status,code in [(401,"invalid_auth"),(403,"forbidden"),
                            (404,"not_found"),(409,"conflict"),(429,"rate_limited"),
                            (500,"server_error"),(302,"unexpected_response")]:
            self.reply(status)
            with self.assertRaisesRegex(ApiError,code):
                await self.client.zones()

    async def test_bad_payload_and_no_arbitrary_write(self):
        self.reply(200,{})
        with self.assertRaisesRegex(ApiError,"unexpected_response"):
            await self.client.zones()
        with self.assertRaisesRegex(ApiError,"protected"):
            await self.client.create(ZONE.id,{"type":"A"})
        with self.assertRaisesRegex(ApiError,"unexpected_response"):
            await self.client.records("..")


class ManagerTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = FakeStore()
        self.manager = CnameManager(self.store)
        await self.manager.load()
        self.api = FakeApi()

    async def create(self, name="git", target="domain.de"):
        return await self.manager.create(self.api,ZONE,name,target,300)

    async def test_create_edit_delete_and_persist(self):
        new = await self.create()
        self.assertTrue(self.manager.is_managed(ZONE,new))
        restarted = CnameManager(self.store)
        await restarted.load()
        self.assertTrue(restarted.is_managed(ZONE,new))
        edited = await restarted.edit(self.api,ZONE,new,"gitea","domain.de",600)
        self.assertEqual(edited.name,"gitea.domain.de.")
        self.assertTrue(restarted.is_managed(ZONE,edited))
        self.assertFalse(restarted.is_managed(ZONE,new))
        await restarted.delete(self.api,ZONE,edited,confirmed=True)
        self.assertEqual(self.api.items,[PROVIDER,A_RECORD,HOST])
        self.assertFalse(restarted.is_managed(ZONE,edited))
        self.assertEqual([x[0] for x in self.api.writes],["POST","PUT","DELETE"])

    async def test_preexisting_provider_is_protected(self):
        for existing in (PROVIDER,A_RECORD,HOST):
            self.assertFalse(self.manager.is_managed(ZONE,existing))
            with self.assertRaisesRegex(ApiError,"protected"):
                await self.manager.edit(self.api,ZONE,existing,"changed","domain.de",300)
            with self.assertRaisesRegex(ApiError,"protected"):
                await self.manager.delete(self.api,ZONE,existing,confirmed=True)
        self.assertEqual(self.api.writes,[])
        self.assertEqual(self.api.items,[PROVIDER,A_RECORD,HOST])

    async def test_name_conflicts(self):
        # Existing CNAME, other record types (A at apex is covered by apex_forbidden)
        # and YDNS DynDNS hosts (records with host_id) are never overwritten.
        for name in ("MAIL","mail.domain.de.","router"):
            with self.assertRaisesRegex(ApiError,"conflict"):
                await self.create(name)
        new=await self.create()
        with self.assertRaisesRegex(ApiError,"conflict"):
            await self.manager.edit(self.api,ZONE,new,"mail","domain.de",300)
        self.assertEqual(len(self.api.writes),1)

    async def test_external_change_fails_closed(self):
        new = await self.create()
        changed = replace(new, content="external.example.", updated_at=99)
        self.api.items[-1] = changed
        self.assertFalse(self.manager.is_managed(ZONE,changed))
        with self.assertRaisesRegex(ApiError,"protected"):
            await self.manager.delete(self.api,ZONE,new,confirmed=True)
        with self.assertRaisesRegex(ApiError,"protected"):
            await self.manager.edit(self.api,ZONE,changed,"git","domain.de",300)
        self.assertEqual(len(self.api.writes),1)

    async def test_confirmation_required(self):
        new=await self.create()
        with self.assertRaisesRegex(ApiError,"confirmation_required"):
            await self.manager.delete(self.api,ZONE,new,confirmed=False)
        self.assertEqual(len(self.api.writes),1)

    async def test_read_only_and_secondary(self):
        for z in [replace(ZONE,role="viewer"),replace(ZONE,mode="secondary")]:
            self.api.zone=z
            with self.assertRaisesRegex(ApiError,"forbidden"):
                await self.create()
        self.assertFalse(self.api.writes)

    async def test_cname_loop(self):
        await self.create("a","b.domain.de")
        with self.assertRaisesRegex(ApiError,"cname_loop"):
            await self.create("b","a.domain.de")
        self.assertEqual(len(self.api.writes),1)

    async def test_write_tracking_error_protects_record(self):
        self.store.fail=True
        with self.assertRaisesRegex(ApiError,"tracking_failed"):
            await self.create()
        written=self.api.items[-1]
        self.assertFalse(self.manager.is_managed(ZONE,written))
        with self.assertRaisesRegex(ApiError,"protected"):
            await self.manager.delete(self.api,ZONE,written,confirmed=True)

    async def test_missing_store_protects_all(self):
        new=await self.create()
        restarted=CnameManager(FakeStore())
        await restarted.load()
        self.assertFalse(restarted.is_managed(ZONE,new))
        with self.assertRaisesRegex(ApiError,"protected"):
            await restarted.delete(self.api,ZONE,new,confirmed=True)

    async def test_rate_limit_blocks_further_calls(self):
        mock=AsyncMock(side_effect=ApiError("rate_limited",120))
        with self.assertRaisesRegex(ApiError,"rate_limited"):
            await self.manager.call(mock)
        with self.assertRaisesRegex(ApiError,"rate_limited"):
            await self.manager.call(mock)
        mock.assert_awaited_once()


class RetryAfterTests(TestCase):
    def test_retry_after(self):
        self.assertEqual(retry_seconds("120"), 120)
        self.assertEqual(retry_seconds("5"), 60)
        self.assertEqual(retry_seconds(None), 900)
        self.assertEqual(retry_seconds("garbage"), 900)

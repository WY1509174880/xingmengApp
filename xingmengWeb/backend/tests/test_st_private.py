import base64
import uuid
import pytest
from app.modules.stories import st_private, st_vectors
from tests.test_st_operations import session_for
from tests.conftest import register_user


@pytest.mark.asyncio
async def test_private_workspace(client, tmp_path, monkeypatch):
    monkeypatch.setattr(st_private, "ROOT", tmp_path)
    h, url, first = await session_for(client, "st_file_owner")
    other, _ = await register_user(client, "st_file_other")

    async def call(operation, body, headers=h, branch=first, status=200):
        response = await client.post(url + "/st-private", headers=headers,
                                     json=dict(branch_id=branch, path="/api/"+operation, body=body))
        if status == 403:
            assert response.status_code == status
            return
        data = response.json()
        assert data["status"] == status, data
        return data["body"]

    payload = base64.b64encode("甲板记录".encode()).decode()
    for name in ("../x", "..\\x", "a:b", "CON", ".env"):
        await call("files/upload", {"name":name, "data":payload}, status=400)
    file = await call("files/upload", {"name":"航行.json", "data":payload})
    assert (await call("files/read",file))["data"] == payload
    assert await call("files/verify", {"urls":[file["path"]]}) == {file["path"]:True}
    assert await call("files/list",{"prefix":"航"}) == ["航行.json"]
    await call("files/read",file,headers=other,status=403)
    await call("files/read",file,branch=str(uuid.uuid4()),status=403)
    await call("files/delete",file)
    await call("files/read",file,status=404)
    await call("quick-replies/save",{"name":"甲板","qrList":[{"message":"起航"}]})
    await call("settings/save",{"theme":"story"})
    assert (await call("settings/get",{}))["quickReplyPresets"][0]["name"] == "甲板"
    await call("quick-replies/delete",{"name":"甲板"})
    assert not (await call("settings/get",{}))["quickReplyPresets"]


def test_vectors(tmp_path):
    if not (st_vectors.MODEL/"model_quantized.onnx").exists():
        pytest.skip("optional local BGE model not installed")
    def run(op, key="A", **args):
        return st_vectors.vectors(tmp_path,op,dict(collectionId=key, **args))
    rows=[dict(hash=1,index=3,text="酒楼里摆着一桌佳肴"),dict(hash=2,index=4,text="飞船驶向银河")]
    run("insert",items=rows)
    run("insert",items=rows)
    assert run("list")==[1,2]
    assert run("query",searchText="我肚子很饿",topK=1)["metadata"]==rows[:1]
    run("insert","B",items=[dict(hash=3,text="港口有一艘船")])
    assert run("query-multi",collectionIds=["A","B"],searchText="港口有一艘船",topK=1)["B"]["hashes"]==[3]
    run("delete",hashes=[1])
    assert run("list")==[2]
    run("purge")
    assert not run("list") and run("list","B")
    run("purge-all")
    assert not run("list","B")

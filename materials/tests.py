"""端到端测试，覆盖全部业务流程与状态机边界。"""
import json

from django.test import Client, TestCase


class BaseAPITestCase(TestCase):
    def setUp(self):
        self.client = Client()

    def post(self, url, payload=None):
        return self.client.post(
            url,
            data=json.dumps(payload or {}),
            content_type="application/json",
        )

    def get(self, url):
        return self.client.get(url)

    def create_material(self, code="MAT-001", business_line="finance"):
        resp = self.post(
            "/api/v1/materials",
            {
                "material_code": code,
                "title": "入职培训手册",
                "target_role": "新员工",
                "maintainer_name": "张三",
                "business_line": business_line,
            },
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.json()

    def add_version(self, material_id):
        resp = self.post(
            f"/api/v1/materials/{material_id}/versions",
            {"summary": "首版", "change_note": "初始化"},
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.json()

    def _pass_review(self, version_id):
        """让双角色（content_reviewer + compliance_reviewer）都提交通过结论。"""
        for role in ("content_reviewer", "compliance_reviewer"):
            self.post(
                f"/api/v1/versions/{version_id}/comments",
                {
                    "reviewer_name": f"审校-{role}",
                    "reviewer_role": role,
                    "comment_text": "ok",
                    "decision": "pass",
                },
            )

    def full_publish(self, material_id):
        """走完 draft->...->published，返回版本 dict。"""
        version = self.add_version(material_id)
        vid = version["id"]
        self.post(f"/api/v1/versions/{vid}/submit")
        self._pass_review(vid)
        self.post(f"/api/v1/versions/{vid}/approve")
        self.post(
            f"/api/v1/versions/{vid}/publish",
            {"publish_scope": "全员", "publish_note": "上线"},
        )
        return version


class MaterialTests(BaseAPITestCase):
    def test_create_material(self):
        data = self.create_material()
        self.assertEqual(data["material_code"], "MAT-001")
        self.assertFalse(data["archived"])

    def test_duplicate_material_code(self):
        self.create_material()
        resp = self.post(
            "/api/v1/materials",
            {
                "material_code": "MAT-001",
                "title": "x",
                "target_role": "y",
                "maintainer_name": "z",
                "business_line": "b",
            },
        )
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "DUPLICATE_MATERIAL_CODE")

    def test_create_material_missing_field(self):
        resp = self.post("/api/v1/materials", {"material_code": "X"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error_code"], "VALIDATION_ERROR")

    def test_archive_material(self):
        m = self.create_material()
        resp = self.post(f"/api/v1/materials/{m['id']}/archive")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["archived"])

    def test_archive_twice(self):
        m = self.create_material()
        self.post(f"/api/v1/materials/{m['id']}/archive")
        resp = self.post(f"/api/v1/materials/{m['id']}/archive")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "ALREADY_ARCHIVED")

    def test_archive_missing_material(self):
        resp = self.post("/api/v1/materials/9999/archive")
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.json()["error_code"], "NOT_FOUND")


class VersionFlowTests(BaseAPITestCase):
    def test_add_version_increments_no(self):
        m = self.create_material()
        v1 = self.add_version(m["id"])
        v2 = self.add_version(m["id"])
        self.assertEqual(v1["version_no"], 1)
        self.assertEqual(v2["version_no"], 2)
        self.assertEqual(v1["flow_status"], "draft")

    def test_add_version_on_archived(self):
        m = self.create_material()
        self.post(f"/api/v1/materials/{m['id']}/archive")
        resp = self.post(f"/api/v1/materials/{m['id']}/versions", {"summary": "x"})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "MATERIAL_ARCHIVED")

    def test_submit_and_approve(self):
        m = self.create_material()
        v = self.add_version(m["id"])
        vid = v["id"]
        r = self.post(f"/api/v1/versions/{vid}/submit")
        self.assertEqual(r.json()["flow_status"], "under_review")
        self._pass_review(vid)
        r = self.post(f"/api/v1/versions/{vid}/approve")
        self.assertEqual(r.json()["flow_status"], "approved")

    def test_approve_from_draft_forbidden(self):
        m = self.create_material()
        v = self.add_version(m["id"])
        resp = self.post(f"/api/v1/versions/{v['id']}/approve")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "INVALID_STATE_TRANSITION")

    def test_reject_back_to_draft(self):
        m = self.create_material()
        v = self.add_version(m["id"])
        vid = v["id"]
        self.post(f"/api/v1/versions/{vid}/submit")
        r = self.post(f"/api/v1/versions/{vid}/reject")
        self.assertEqual(r.json()["flow_status"], "draft")

    def test_comment_reject_auto_back_to_draft(self):
        m = self.create_material()
        v = self.add_version(m["id"])
        vid = v["id"]
        self.post(f"/api/v1/versions/{vid}/submit")
        r = self.post(
            f"/api/v1/versions/{vid}/comments",
            {
                "reviewer_name": "王五",
                "reviewer_role": "compliance_reviewer",
                "decision": "reject",
            },
        )
        self.assertEqual(r.status_code, 201)
        history = self.get(f"/api/v1/materials/{m['id']}/version-history").json()
        self.assertEqual(history["versions"][0]["flow_status"], "draft")

    def test_comment_on_non_review_version(self):
        m = self.create_material()
        v = self.add_version(m["id"])
        resp = self.post(
            f"/api/v1/versions/{v['id']}/comments",
            {"reviewer_name": "a", "reviewer_role": "b", "decision": "pass"},
        )
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "NOT_UNDER_REVIEW")

    def test_comment_invalid_decision(self):
        m = self.create_material()
        v = self.add_version(m["id"])
        self.post(f"/api/v1/versions/{v['id']}/submit")
        resp = self.post(
            f"/api/v1/versions/{v['id']}/comments",
            {"reviewer_name": "a", "reviewer_role": "b", "decision": "maybe"},
        )
        self.assertEqual(resp.status_code, 400)


class PublishWithdrawTests(BaseAPITestCase):
    def test_full_publish_flow(self):
        m = self.create_material()
        v = self.full_publish(m["id"])
        cur = self.get(f"/api/v1/materials/{m['id']}/current-publication")
        self.assertEqual(cur.status_code, 200)
        self.assertEqual(cur.json()["version"]["id"], v["id"])
        self.assertTrue(cur.json()["publication"]["active"])

    def test_publish_requires_approved(self):
        m = self.create_material()
        v = self.add_version(m["id"])
        resp = self.post(f"/api/v1/versions/{v['id']}/publish", {})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "INVALID_STATE_TRANSITION")

    def test_publish_supersedes_previous(self):
        m = self.create_material()
        self.full_publish(m["id"])
        v2 = self.full_publish(m["id"])
        cur = self.get(f"/api/v1/materials/{m['id']}/current-publication").json()
        self.assertEqual(cur["version"]["id"], v2["id"])
        # 仅一条有效发布
        from materials.models import Publication

        self.assertEqual(
            Publication.objects.filter(
                version__material_id=m["id"], active=True
            ).count(),
            1,
        )

    def test_publish_archived_material(self):
        m = self.create_material()
        v = self.add_version(m["id"])
        vid = v["id"]
        self.post(f"/api/v1/versions/{vid}/submit")
        self._pass_review(vid)
        self.post(f"/api/v1/versions/{vid}/approve")
        self.post(f"/api/v1/materials/{m['id']}/archive")
        resp = self.post(f"/api/v1/versions/{vid}/publish", {})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "MATERIAL_ARCHIVED")

    def test_withdraw(self):
        m = self.create_material()
        v = self.full_publish(m["id"])
        resp = self.post(
            f"/api/v1/versions/{v['id']}/withdraw", {"reason": "内容过期"}
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["flow_status"], "withdrawn")
        cur = self.get(f"/api/v1/materials/{m['id']}/current-publication")
        self.assertEqual(cur.status_code, 404)

    def test_withdraw_requires_published(self):
        m = self.create_material()
        v = self.add_version(m["id"])
        resp = self.post(f"/api/v1/versions/{v['id']}/withdraw", {})
        self.assertEqual(resp.status_code, 409)

    def test_current_publication_none(self):
        m = self.create_material()
        resp = self.get(f"/api/v1/materials/{m['id']}/current-publication")
        self.assertEqual(resp.status_code, 404)


class QueryStatsTests(BaseAPITestCase):
    def test_version_history_order(self):
        m = self.create_material()
        self.add_version(m["id"])
        self.add_version(m["id"])
        resp = self.get(f"/api/v1/materials/{m['id']}/version-history")
        self.assertEqual(resp.status_code, 200)
        vers = resp.json()["versions"]
        self.assertEqual([v["version_no"] for v in vers], [2, 1])

    def test_pending_by_business_line(self):
        m1 = self.create_material(code="A-1", business_line="finance")
        m2 = self.create_material(code="B-1", business_line="hr")
        # finance 有两个待审
        for _ in range(2):
            v = self.add_version(m1["id"])
            self.post(f"/api/v1/versions/{v['id']}/submit")
        # hr 有一个待审
        v = self.add_version(m2["id"])
        self.post(f"/api/v1/versions/{v['id']}/submit")
        # 一个 draft 不计
        self.add_version(m2["id"])
        resp = self.get("/api/v1/stats/pending-by-business-line")
        self.assertEqual(resp.status_code, 200)
        data = {
            row["business_line"]: row["pending_count"]
            for row in resp.json()["business_lines"]
        }
        self.assertEqual(data["finance"], 2)
        self.assertEqual(data["hr"], 1)


class ErrorFormatTests(BaseAPITestCase):
    def test_method_not_allowed(self):
        resp = self.get("/api/v1/materials")
        self.assertEqual(resp.status_code, 405)
        self.assertEqual(resp.json()["error_code"], "METHOD_NOT_ALLOWED")

    def test_invalid_json(self):
        resp = self.client.post(
            "/api/v1/materials", data="not-json", content_type="application/json"
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error_code"], "INVALID_JSON")

    def test_error_shape(self):
        resp = self.post("/api/v1/materials/9999/archive")
        body = resp.json()
        self.assertEqual(set(body.keys()), {"error_code", "message", "details"})

    def test_not_found_route(self):
        resp = self.get("/api/v1/nonexistent")
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.json()["error_code"], "NOT_FOUND")


class StateBoundaryTests(BaseAPITestCase):
    """流程状态边界的严格校验。"""

    def _new_version(self):
        m = self.create_material(code="BND-" + str(id(self)))
        v = self.add_version(m["id"])
        return m, v

    def test_approve_without_submit(self):
        # 未送审（draft）不能批准
        _, v = self._new_version()
        resp = self.post(f"/api/v1/versions/{v['id']}/approve")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "INVALID_STATE_TRANSITION")

    def test_reject_only_under_review(self):
        # 未送审（draft）不能驳回
        _, v = self._new_version()
        resp = self.post(f"/api/v1/versions/{v['id']}/reject")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "INVALID_STATE_TRANSITION")

    def test_publish_without_approve(self):
        # 未批准（under_review）不能发布
        _, v = self._new_version()
        self.post(f"/api/v1/versions/{v['id']}/submit")
        resp = self.post(f"/api/v1/versions/{v['id']}/publish", {})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "INVALID_STATE_TRANSITION")

    def test_submit_only_from_draft(self):
        # 已送审的版本不能重复送审
        _, v = self._new_version()
        self.post(f"/api/v1/versions/{v['id']}/submit")
        resp = self.post(f"/api/v1/versions/{v['id']}/submit")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "INVALID_STATE_TRANSITION")

    def test_approve_after_withdraw(self):
        # 撤回后的版本不能再次批准
        m = self.create_material(code="WD-1")
        v = self.full_publish(m["id"])
        self.post(f"/api/v1/versions/{v['id']}/withdraw", {"reason": "过期"})
        resp = self.post(f"/api/v1/versions/{v['id']}/approve")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "INVALID_STATE_TRANSITION")

    def test_publish_after_withdraw(self):
        # 撤回后的版本不能再次发布
        m = self.create_material(code="WD-2")
        v = self.full_publish(m["id"])
        self.post(f"/api/v1/versions/{v['id']}/withdraw", {"reason": "过期"})
        resp = self.post(f"/api/v1/versions/{v['id']}/publish", {})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "INVALID_STATE_TRANSITION")


class ArchivedMaterialTests(BaseAPITestCase):
    """归档材料的写操作全部拦截，历史查询仍可用。"""

    def _archived_with_version(self):
        m = self.create_material(code="ARC-1")
        v = self.add_version(m["id"])
        self.post(f"/api/v1/materials/{m['id']}/archive")
        return m, v

    def test_archived_cannot_add_version(self):
        m, _ = self._archived_with_version()
        resp = self.post(f"/api/v1/materials/{m['id']}/versions", {"summary": "x"})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "MATERIAL_ARCHIVED")

    def test_archived_cannot_submit(self):
        _, v = self._archived_with_version()
        resp = self.post(f"/api/v1/versions/{v['id']}/submit")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "MATERIAL_ARCHIVED")

    def test_archived_cannot_publish(self):
        # 归档前先推进到 approved，再归档，验证发布被拦截
        m = self.create_material(code="ARC-2")
        v = self.add_version(m["id"])
        vid = v["id"]
        self.post(f"/api/v1/versions/{vid}/submit")
        self._pass_review(vid)
        self.post(f"/api/v1/versions/{vid}/approve")
        self.post(f"/api/v1/materials/{m['id']}/archive")
        resp = self.post(f"/api/v1/versions/{vid}/publish", {})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "MATERIAL_ARCHIVED")

    def test_archived_history_still_available(self):
        m, _ = self._archived_with_version()
        resp = self.get(f"/api/v1/materials/{m['id']}/version-history")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["material"]["archived"])
        self.assertEqual(len(resp.json()["versions"]), 1)


class MultiRoleReviewTests(BaseAPITestCase):
    """多角色审校规则：需 content_reviewer + compliance_reviewer 双双通过才可批准。"""

    def _submitted_version(self, code="MRR-1"):
        m = self.create_material(code=code)
        v = self.add_version(m["id"])
        self.post(f"/api/v1/versions/{v['id']}/submit")
        return m, v

    def _comment(self, version_id, role, decision, name="审校员"):
        return self.post(
            f"/api/v1/versions/{version_id}/comments",
            {
                "reviewer_name": name,
                "reviewer_role": role,
                "comment_text": "",
                "decision": decision,
            },
        )

    def test_approve_missing_compliance_role(self):
        # 只有 content_reviewer 通过，缺 compliance_reviewer，不能批准
        _, v = self._submitted_version()
        self._comment(v["id"], "content_reviewer", "pass")
        resp = self.post(f"/api/v1/versions/{v['id']}/approve")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "MISSING_REVIEW_APPROVAL")
        self.assertIn("compliance_reviewer", resp.json()["details"]["missing_roles"])

    def test_approve_missing_content_role(self):
        # 只有 compliance_reviewer 通过，缺 content_reviewer，不能批准
        _, v = self._submitted_version()
        self._comment(v["id"], "compliance_reviewer", "pass")
        resp = self.post(f"/api/v1/versions/{v['id']}/approve")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "MISSING_REVIEW_APPROVAL")
        self.assertIn("content_reviewer", resp.json()["details"]["missing_roles"])

    def test_approve_no_reviews(self):
        _, v = self._submitted_version()
        resp = self.post(f"/api/v1/versions/{v['id']}/approve")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "MISSING_REVIEW_APPROVAL")
        self.assertEqual(
            set(resp.json()["details"]["missing_roles"]),
            {"content_reviewer", "compliance_reviewer"},
        )

    def test_approve_both_roles_pass(self):
        # 双角色均通过后可批准进入 approved
        _, v = self._submitted_version()
        self._comment(v["id"], "content_reviewer", "pass")
        self._comment(v["id"], "compliance_reviewer", "pass")
        resp = self.post(f"/api/v1/versions/{v['id']}/approve")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["flow_status"], "approved")

    def test_any_role_reject_back_to_draft(self):
        # 一角色通过、另一角色驳回 -> 回到 draft，且保留全部意见历史
        m, v = self._submitted_version()
        self._comment(v["id"], "content_reviewer", "pass")
        self._comment(v["id"], "compliance_reviewer", "reject")
        history = self.get(f"/api/v1/materials/{m['id']}/version-history").json()
        version = history["versions"][0]
        self.assertEqual(version["flow_status"], "draft")
        # 意见历史保留（两条）
        from materials.models import ReviewComment

        self.assertEqual(ReviewComment.objects.filter(version_id=v["id"]).count(), 2)

    def test_reject_then_resubmit_requires_fresh_pass(self):
        # 驳回回到 draft 后，旧的 reject 结论仍是该角色最新，需重新提交通过
        m, v = self._submitted_version()
        vid = v["id"]
        self._comment(vid, "content_reviewer", "pass")
        self._comment(vid, "compliance_reviewer", "reject")
        # 重新送审
        self.post(f"/api/v1/versions/{vid}/submit")
        # compliance 最新仍是 reject，直接批准应被拦截
        resp = self.post(f"/api/v1/versions/{vid}/approve")
        self.assertEqual(resp.status_code, 409)
        self.assertIn("compliance_reviewer", resp.json()["details"]["missing_roles"])
        # compliance 重新通过后可批准
        self._comment(vid, "compliance_reviewer", "pass")
        resp = self.post(f"/api/v1/versions/{vid}/approve")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["flow_status"], "approved")

    def test_version_history_shows_review_status(self):
        m, v = self._submitted_version()
        self._comment(v["id"], "content_reviewer", "pass")
        history = self.get(f"/api/v1/materials/{m['id']}/version-history").json()
        review_status = history["versions"][0]["review_status"]
        self.assertEqual(review_status["content_reviewer"], "pass")
        self.assertIsNone(review_status["compliance_reviewer"])


class PublicationUniquenessTests(BaseAPITestCase):
    """发布唯一性：同一材料始终仅一条 active 发布流水，旧记录失效但不删除。"""

    def test_new_publish_deactivates_old(self):
        m = self.create_material(code="PUB-1")
        v1 = self.full_publish(m["id"])
        v2 = self.full_publish(m["id"])
        from materials.models import Publication

        pubs = {
            p.version_id: p.active
            for p in Publication.objects.filter(version__material_id=m["id"])
        }
        # 旧发布失效、新发布有效
        self.assertFalse(pubs[v1["id"]])
        self.assertTrue(pubs[v2["id"]])
        # 仅一条 active
        self.assertEqual(
            Publication.objects.filter(
                version__material_id=m["id"], active=True
            ).count(),
            1,
        )

    def test_old_records_not_deleted(self):
        m = self.create_material(code="PUB-2")
        self.full_publish(m["id"])
        self.full_publish(m["id"])
        self.full_publish(m["id"])
        from materials.models import Publication

        # 三次发布共留三条记录，无删除
        self.assertEqual(
            Publication.objects.filter(version__material_id=m["id"]).count(), 3
        )

    def test_current_publication_returns_required_fields(self):
        m = self.create_material(code="PUB-3")
        v = self.full_publish(m["id"])
        cur = self.get(f"/api/v1/materials/{m['id']}/current-publication").json()
        # 材料信息、版本号、发布时间、发布范围、最近一次审校结论
        self.assertEqual(cur["material"]["material_code"], "PUB-3")
        self.assertEqual(cur["version_no"], v["version_no"])
        self.assertIn("published_at", cur)
        self.assertEqual(cur["publish_scope"], "全员")
        self.assertEqual(cur["review_status"]["content_reviewer"], "pass")
        self.assertEqual(cur["review_status"]["compliance_reviewer"], "pass")

    def test_current_publication_tracks_latest(self):
        m = self.create_material(code="PUB-4")
        self.full_publish(m["id"])
        v2 = self.full_publish(m["id"])
        cur = self.get(f"/api/v1/materials/{m['id']}/current-publication").json()
        self.assertEqual(cur["version"]["id"], v2["id"])
        self.assertTrue(cur["publication"]["active"])

    def test_publication_history_lists_all(self):
        m = self.create_material(code="PUB-5")
        v1 = self.full_publish(m["id"])
        v2 = self.full_publish(m["id"])
        hist = self.get(f"/api/v1/materials/{m['id']}/publication-history").json()
        pubs = hist["publications"]
        # 全部发布流水均可查询，最新在前
        self.assertEqual(len(pubs), 2)
        self.assertEqual(pubs[0]["version_id"], v2["id"])
        self.assertTrue(pubs[0]["active"])
        self.assertEqual(pubs[1]["version_id"], v1["id"])
        self.assertFalse(pubs[1]["active"])


class BusinessLineStatsTests(BaseAPITestCase):
    """业务线统计：跨材料/版本/发布流水的积压与发布情况。"""

    def _stats_map(self):
        resp = self.get("/api/v1/stats/business-lines")
        self.assertEqual(resp.status_code, 200)
        return {row["business_line"]: row for row in resp.json()["business_lines"]}

    def test_counts_across_states(self):
        m = self.create_material(code="BL-1", business_line="finance")
        # draft
        self.add_version(m["id"])
        # under_review
        v2 = self.add_version(m["id"])
        self.post(f"/api/v1/versions/{v2['id']}/submit")
        # approved 未发布
        v3 = self.add_version(m["id"])
        self.post(f"/api/v1/versions/{v3['id']}/submit")
        self._pass_review(v3["id"])
        self.post(f"/api/v1/versions/{v3['id']}/approve")
        stats = self._stats_map()["finance"]
        self.assertEqual(stats["draft_count"], 1)
        self.assertEqual(stats["under_review_count"], 1)
        self.assertEqual(stats["approved_count"], 1)
        self.assertEqual(stats["active_publication_count"], 0)
        self.assertEqual(stats["archived_count"], 0)
        self.assertIsNone(stats["last_published_at"])

    def test_active_publication_count(self):
        m = self.create_material(code="BL-2", business_line="hr")
        self.full_publish(m["id"])
        # 再发一版，旧发布失效，有效材料仍只算 1
        self.full_publish(m["id"])
        stats = self._stats_map()["hr"]
        self.assertEqual(stats["active_publication_count"], 1)
        self.assertIsNotNone(stats["last_published_at"])

    def test_archived_counts_but_not_active_publication(self):
        m = self.create_material(code="BL-3", business_line="ops")
        self.full_publish(m["id"])
        # 归档材料：仍计入 archived，但不计入有效发布
        self.post(f"/api/v1/materials/{m['id']}/archive")
        stats = self._stats_map()["ops"]
        self.assertEqual(stats["archived_count"], 1)
        self.assertEqual(stats["active_publication_count"], 0)
        # last_published_at 仍保留历史发布时间
        self.assertIsNotNone(stats["last_published_at"])

    def test_separate_business_lines(self):
        m1 = self.create_material(code="BL-4", business_line="finance")
        m2 = self.create_material(code="BL-5", business_line="legal")
        self.full_publish(m1["id"])
        v = self.add_version(m2["id"])
        self.post(f"/api/v1/versions/{v['id']}/submit")
        stats = self._stats_map()
        self.assertEqual(stats["finance"]["active_publication_count"], 1)
        self.assertEqual(stats["legal"]["under_review_count"], 1)
        self.assertEqual(stats["legal"]["active_publication_count"], 0)

    def test_material_without_versions_present(self):
        # 没有任何版本/发布的业务线也应出现，计数全 0
        self.create_material(code="BL-6", business_line="empty-line")
        stats = self._stats_map()["empty-line"]
        self.assertEqual(stats["draft_count"], 0)
        self.assertEqual(stats["under_review_count"], 0)
        self.assertEqual(stats["approved_count"], 0)
        self.assertEqual(stats["active_publication_count"], 0)
        self.assertEqual(stats["archived_count"], 0)
        self.assertIsNone(stats["last_published_at"])


class ConsistencyCheckTests(BaseAPITestCase):
    """一致性自检：需直接构造脏数据（正常 API 不会产生这些矛盾）。"""

    def _check(self):
        resp = self.get("/api/v1/consistency-check")
        self.assertEqual(resp.status_code, 200)
        return resp.json()

    def _issue_types(self, report, material_code):
        for entry in report["materials"]:
            if entry["material_code"] == material_code:
                return {i["issue_type"] for i in entry["issues"]}
        return set()

    def test_clean_data_is_consistent(self):
        m = self.create_material(code="CC-OK")
        self.full_publish(m["id"])
        report = self._check()
        self.assertTrue(report["consistent"])
        self.assertEqual(report["issue_count"], 0)
        self.assertEqual(report["materials"], [])

    def test_multiple_active_publications(self):
        from materials.models import Publication, Version

        m = self.create_material(code="CC-1")
        self.full_publish(m["id"])
        # 手动再插一条 active 发布流水，制造矛盾
        version = Version.objects.filter(material_id=m["id"]).first()
        Publication.objects.create(version=version, active=True)
        report = self._check()
        self.assertFalse(report["consistent"])
        self.assertIn(
            "MULTIPLE_ACTIVE_PUBLICATIONS", self._issue_types(report, "CC-1")
        )

    def test_publication_on_non_published_version(self):
        from materials.models import Publication, Version

        m = self.create_material(code="CC-2")
        v = self.add_version(m["id"])  # draft
        Publication.objects.create(
            version=Version.objects.get(pk=v["id"]), active=True
        )
        report = self._check()
        self.assertIn(
            "PUBLICATION_ON_NON_PUBLISHED", self._issue_types(report, "CC-2")
        )

    def test_archived_with_under_review(self):
        from materials.models import Material, Version

        m = self.create_material(code="CC-3")
        v = self.add_version(m["id"])
        self.post(f"/api/v1/versions/{v['id']}/submit")  # under_review
        # 绕过 API 直接归档材料
        Material.objects.filter(pk=m["id"]).update(archived=True)
        report = self._check()
        self.assertIn(
            "ARCHIVED_WITH_UNDER_REVIEW", self._issue_types(report, "CC-3")
        )

    def test_approved_missing_review(self):
        from materials.models import Version

        m = self.create_material(code="CC-4")
        v = self.add_version(m["id"])
        # 直接把版本状态改为 approved，但没有任何审校意见
        Version.objects.filter(pk=v["id"]).update(flow_status="approved")
        report = self._check()
        types = self._issue_types(report, "CC-4")
        self.assertIn("APPROVED_MISSING_REVIEW", types)

    def test_withdrawn_with_active_publication(self):
        from materials.models import Version

        m = self.create_material(code="CC-5")
        v = self.full_publish(m["id"])
        # 把版本状态改为 withdrawn，但保留 active 发布流水
        Version.objects.filter(pk=v["id"]).update(flow_status="withdrawn")
        report = self._check()
        self.assertIn(
            "WITHDRAWN_WITH_ACTIVE_PUBLICATION", self._issue_types(report, "CC-5")
        )

    def test_grouped_by_material_code(self):
        from materials.models import Publication, Version

        m = self.create_material(code="CC-6")
        self.full_publish(m["id"])
        version = Version.objects.filter(material_id=m["id"]).first()
        # 同一材料制造两类问题
        Publication.objects.create(version=version, active=True)
        Version.objects.filter(pk=version.id).update(flow_status="withdrawn")
        report = self._check()
        entries = [e for e in report["materials"] if e["material_code"] == "CC-6"]
        # 该材料只出现一次，问题聚合在一起
        self.assertEqual(len(entries), 1)
        self.assertGreaterEqual(len(entries[0]["issues"]), 2)

    def test_issue_count_matches(self):
        from materials.models import Version

        m = self.create_material(code="CC-7")
        v = self.add_version(m["id"])
        Version.objects.filter(pk=v["id"]).update(flow_status="approved")
        report = self._check()
        total = sum(len(e["issues"]) for e in report["materials"])
        self.assertEqual(report["issue_count"], total)

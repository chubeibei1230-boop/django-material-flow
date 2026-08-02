import json

from django.test import Client, TestCase

from .models import (
    Material,
    MaterialVersion,
    PublishRecord,
    ReviewComment,
    WithdrawRecord,
)


class ApiTestCase(TestCase):
    def setUp(self):
        self.client = Client()

    def _post(self, url, payload=None):
        return self.client.post(
            url,
            data=json.dumps(payload or {}),
            content_type="application/json",
        )

    def _create_material(self, code="M-001", line="sales"):
        resp = self._post(
            "/api/v1/materials",
            {
                "material_code": code,
                "title": "新员工培训手册",
                "target_role": "new_employee",
                "maintainer_name": "张三",
                "business_line": line,
            },
        )
        assert resp.status_code == 201, resp.content
        return resp.json()["material"]

    def _create_version(self, material_id, version_no="v1.0"):
        resp = self._post(
            f"/api/v1/materials/{material_id}/versions",
            {
                "version_no": version_no,
                "summary": "初始版本",
                "change_note": "首次编写",
            },
        )
        assert resp.status_code == 201, resp.content
        return resp.json()["version"]

    def _comment(self, version_id, role, decision, text="ok"):
        return self._post(
            f"/api/v1/versions/{version_id}/comments",
            {
                "reviewer_name": f"{role}-张三",
                "reviewer_role": role,
                "comment_text": text,
                "decision": decision,
            },
        )

    def _pass_review(self, version_id):
        """双角色均提交通过结论。"""
        for role in ("content_reviewer", "compliance_reviewer"):
            resp = self._comment(version_id, role, "pass")
            assert resp.status_code == 201, resp.content


class MaterialApiTests(ApiTestCase):
    def test_create_material(self):
        material = self._create_material()
        self.assertEqual(material["material_code"], "M-001")
        self.assertFalse(material["archived"])

    def test_create_material_missing_field(self):
        resp = self._post("/api/v1/materials", {"material_code": "M-002"})
        self.assertEqual(resp.status_code, 400)
        body = resp.json()
        self.assertEqual(body["error_code"], "VALIDATION_ERROR")
        self.assertIn("title", body["details"]["missing_fields"])

    def test_duplicate_material_code(self):
        self._create_material()
        resp = self._post(
            "/api/v1/materials",
            {
                "material_code": "M-001",
                "title": "重复",
                "target_role": "r",
                "maintainer_name": "m",
                "business_line": "sales",
            },
        )
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "MATERIAL_CODE_DUPLICATED")

    def test_archive_material(self):
        material = self._create_material()
        resp = self._post(f"/api/v1/materials/{material['material_id']}/archive")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["material"]["archived"])
        # 归档后不可再新增版本
        resp = self._post(
            f"/api/v1/materials/{material['material_id']}/versions",
            {"version_no": "v1", "summary": "s", "change_note": "c"},
        )
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "MATERIAL_ARCHIVED")

    def test_archive_missing_material_404(self):
        resp = self._post("/api/v1/materials/999/archive")
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.json()["error_code"], "MATERIAL_NOT_FOUND")

    def test_invalid_json(self):
        resp = self.client.post(
            "/api/v1/materials", data="{bad", content_type="application/json"
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error_code"], "INVALID_JSON")


class FlowTests(ApiTestCase):
    def _flow_to_approved(self):
        material = self._create_material()
        version = self._create_version(material["material_id"])
        vid = version["version_id"]
        resp = self._post(f"/api/v1/versions/{vid}/submit")
        assert resp.status_code == 200, resp.content
        self._pass_review(vid)
        resp = self._post(f"/api/v1/versions/{vid}/approve")
        assert resp.status_code == 200, resp.content
        return material, vid

    def test_full_flow_publish_then_withdraw(self):
        material, vid = self._flow_to_approved()

        resp = self._post(
            f"/api/v1/versions/{vid}/publish",
            {"publish_scope": "all", "publish_note": "全员发布"},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["version"]["flow_status"], "published")
        self.assertTrue(body["publication"]["active"])

        # 当前有效发布可查询
        resp = self.client.get(
            f"/api/v1/materials/{material['material_id']}/current-publication"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["publication"]["version_id"], vid)

        resp = self._post(
            f"/api/v1/versions/{vid}/withdraw",
            {"operator_name": "李四", "withdraw_reason": "内容过期"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["version"]["flow_status"], "withdrawn")
        self.assertTrue(
            WithdrawRecord.objects.filter(version_id=vid).exists()
        )
        self.assertFalse(
            PublishRecord.objects.get(version_id=vid).active
        )

        # 撤回后无有效发布
        resp = self.client.get(
            f"/api/v1/materials/{material['material_id']}/current-publication"
        )
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.json()["error_code"], "PUBLICATION_NOT_FOUND")

    def test_illegal_transitions(self):
        material = self._create_material()
        version = self._create_version(material["material_id"])
        vid = version["version_id"]

        # draft 直接批准 -> 409
        resp = self._post(f"/api/v1/versions/{vid}/approve")
        self.assertEqual(resp.status_code, 409)
        body = resp.json()
        self.assertEqual(body["error_code"], "INVALID_STATE_TRANSITION")
        self.assertEqual(body["details"]["current_status"], "draft")
        self.assertEqual(body["details"]["target_status"], "approved")

        # draft 直接发布 -> 409
        resp = self._post(
            f"/api/v1/versions/{vid}/publish", {"publish_scope": "all"}
        )
        self.assertEqual(resp.status_code, 409)

    def test_reject_back_to_draft_and_resubmit(self):
        material = self._create_material()
        version = self._create_version(material["material_id"])
        vid = version["version_id"]
        self._post(f"/api/v1/versions/{vid}/submit")

        resp = self._post(
            f"/api/v1/versions/{vid}/reject",
            {
                "reason": "错别字较多",
                "reviewer_name": "王五",
                "reviewer_role": "审校",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["version"]["flow_status"], "draft")
        version = MaterialVersion.objects.get(pk=vid)
        self.assertTrue(version.comments.filter(decision="reject").exists())

        # 驳回后可再次送审并走完流程
        self.assertEqual(self._post(f"/api/v1/versions/{vid}/submit").status_code, 200)
        self._pass_review(vid)
        self.assertEqual(self._post(f"/api/v1/versions/{vid}/approve").status_code, 200)
        resp = self._post(f"/api/v1/versions/{vid}/publish", {"publish_scope": "all"})
        self.assertEqual(resp.status_code, 200)

    def test_comment_only_when_under_review(self):
        material = self._create_material()
        version = self._create_version(material["material_id"])
        vid = version["version_id"]
        resp = self._post(
            f"/api/v1/versions/{vid}/comments",
            {
                "reviewer_name": "赵六",
                "reviewer_role": "content_reviewer",
                "comment_text": "OK",
                "decision": "pass",
            },
        )
        self.assertEqual(resp.status_code, 409)

        self._post(f"/api/v1/versions/{vid}/submit")
        resp = self._post(
            f"/api/v1/versions/{vid}/comments",
            {
                "reviewer_name": "赵六",
                "reviewer_role": "content_reviewer",
                "comment_text": "OK",
                "decision": "pass",
            },
        )
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.json()["comment"]["decision"], "pass")

    def test_publish_deactivates_previous_record(self):
        material = self._create_material()
        v1 = self._create_version(material["material_id"], "v1.0")
        v2 = self._create_version(material["material_id"], "v2.0")
        for v in (v1, v2):
            vid = v["version_id"]
            self._post(f"/api/v1/versions/{vid}/submit")
            self._pass_review(vid)
            self._post(f"/api/v1/versions/{vid}/approve")
            self._post(f"/api/v1/versions/{vid}/publish", {"publish_scope": "all"})

        records = PublishRecord.objects.order_by("id")
        self.assertEqual(records.count(), 2)
        self.assertFalse(records[0].active)
        self.assertTrue(records[1].active)

        resp = self.client.get(
            f"/api/v1/materials/{material['material_id']}/current-publication"
        )
        self.assertEqual(resp.json()["version"]["version_no"], "v2.0")


class QueryTests(ApiTestCase):
    def test_version_history(self):
        material = self._create_material()
        self._create_version(material["material_id"], "v1.0")
        self._create_version(material["material_id"], "v2.0")
        resp = self.client.get(
            f"/api/v1/materials/{material['material_id']}/version-history"
        )
        self.assertEqual(resp.status_code, 200)
        versions = resp.json()["versions"]
        self.assertEqual(len(versions), 2)
        self.assertEqual(versions[0]["version_no"], "v2.0")
        self.assertEqual(
            {v["flow_status"] for v in versions}, {"draft"}
        )

    def test_version_history_material_not_found(self):
        resp = self.client.get("/api/v1/materials/999/version-history")
        self.assertEqual(resp.status_code, 404)

    def test_pending_review_stats_by_business_line(self):
        m1 = self._create_material("M-A", "sales")
        m2 = self._create_material("M-B", "sales")
        m3 = self._create_material("M-C", "tech")

        v1 = self._create_version(m1["material_id"], "v1")
        v2 = self._create_version(m2["material_id"], "v1")
        v3 = self._create_version(m3["material_id"], "v1")

        self._post(f"/api/v1/versions/{v1['version_id']}/submit")
        self._post(f"/api/v1/versions/{v2['version_id']}/submit")
        self._post(f"/api/v1/versions/{v3['version_id']}/submit")
        # v3 批准后不再计入待审
        self._pass_review(v3["version_id"])
        self._post(f"/api/v1/versions/{v3['version_id']}/approve")

        resp = self.client.get("/api/v1/stats/pending-reviews")
        self.assertEqual(resp.status_code, 200)
        stats = {s["business_line"]: s["pending_count"] for s in resp.json()["stats"]}
        self.assertEqual(stats, {"sales": 2})


class StrictFlowBoundaryTests(ApiTestCase):
    """状态边界：只有 draft 能送审，只有 under_review 能批准/驳回，
    只有 approved 能发布，撤回后不能再次批准。"""

    def test_approve_without_submit(self):
        material = self._create_material()
        version = self._create_version(material["material_id"])
        resp = self._post(f"/api/v1/versions/{version['version_id']}/approve")
        self.assertEqual(resp.status_code, 409)
        body = resp.json()
        self.assertEqual(body["error_code"], "INVALID_STATE_TRANSITION")
        self.assertEqual(body["details"]["current_status"], "draft")
        self.assertEqual(body["details"]["target_status"], "approved")

    def test_reject_without_submit(self):
        material = self._create_material()
        version = self._create_version(material["material_id"])
        resp = self._post(f"/api/v1/versions/{version['version_id']}/reject")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["details"]["current_status"], "draft")

    def test_publish_without_approve(self):
        material = self._create_material()
        version = self._create_version(material["material_id"])
        vid = version["version_id"]
        # draft 直接发布
        resp = self._post(f"/api/v1/versions/{vid}/publish", {"publish_scope": "all"})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["details"]["current_status"], "draft")
        # under_review 未批准发布
        self._post(f"/api/v1/versions/{vid}/submit")
        resp = self._post(f"/api/v1/versions/{vid}/publish", {"publish_scope": "all"})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["details"]["current_status"], "under_review")

    def test_submit_twice_rejected(self):
        material = self._create_material()
        version = self._create_version(material["material_id"])
        vid = version["version_id"]
        self.assertEqual(self._post(f"/api/v1/versions/{vid}/submit").status_code, 200)
        resp = self._post(f"/api/v1/versions/{vid}/submit")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["details"]["current_status"], "under_review")

    def test_approve_after_withdraw(self):
        material = self._create_material()
        version = self._create_version(material["material_id"])
        vid = version["version_id"]
        self._post(f"/api/v1/versions/{vid}/submit")
        self._pass_review(vid)
        self._post(f"/api/v1/versions/{vid}/approve")
        self._post(f"/api/v1/versions/{vid}/publish", {"publish_scope": "all"})
        self._post(f"/api/v1/versions/{vid}/withdraw", {"operator_name": "李四"})

        resp = self._post(f"/api/v1/versions/{vid}/approve")
        self.assertEqual(resp.status_code, 409)
        body = resp.json()
        self.assertEqual(body["error_code"], "INVALID_STATE_TRANSITION")
        self.assertEqual(body["details"]["current_status"], "withdrawn")
        self.assertEqual(body["details"]["target_status"], "approved")


class ArchivedMaterialBoundaryTests(ApiTestCase):
    """归档后：写操作（新增版本/送审/发布）失败，历史查询仍可用。"""

    def _archived_material_with_published_version(self):
        material = self._create_material()
        version = self._create_version(material["material_id"], "v1.0")
        vid = version["version_id"]
        self._post(f"/api/v1/versions/{vid}/submit")
        self._pass_review(vid)
        self._post(f"/api/v1/versions/{vid}/approve")
        self._post(f"/api/v1/versions/{vid}/publish", {"publish_scope": "all"})
        self._post(f"/api/v1/materials/{material['material_id']}/archive")
        return material, vid

    def test_cannot_create_version_after_archive(self):
        material, _ = self._archived_material_with_published_version()
        resp = self._post(
            f"/api/v1/materials/{material['material_id']}/versions",
            {"version_no": "v2.0", "summary": "s", "change_note": "c"},
        )
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "MATERIAL_ARCHIVED")

    def test_cannot_submit_after_archive(self):
        material = self._create_material()
        version = self._create_version(material["material_id"])
        self._post(f"/api/v1/materials/{material['material_id']}/archive")
        resp = self._post(f"/api/v1/versions/{version['version_id']}/submit")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "MATERIAL_ARCHIVED")

    def test_cannot_publish_after_archive(self):
        material = self._create_material()
        version = self._create_version(material["material_id"])
        vid = version["version_id"]
        self._post(f"/api/v1/versions/{vid}/submit")
        self._pass_review(vid)
        self._post(f"/api/v1/versions/{vid}/approve")
        self._post(f"/api/v1/materials/{material['material_id']}/archive")
        resp = self._post(f"/api/v1/versions/{vid}/publish", {"publish_scope": "all"})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error_code"], "MATERIAL_ARCHIVED")

    def test_history_still_available_after_archive(self):
        material, vid = self._archived_material_with_published_version()
        mid = material["material_id"]

        resp = self.client.get(f"/api/v1/materials/{mid}/version-history")
        self.assertEqual(resp.status_code, 200)
        versions = resp.json()["versions"]
        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0]["flow_status"], "published")

        resp = self.client.get(f"/api/v1/materials/{mid}/current-publication")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["publication"]["version_id"], vid)
        self.assertTrue(resp.json()["publication"]["active"])


class UnifiedErrorFormatTests(ApiTestCase):
    """所有错误（含 404/405）必须返回统一 JSON，而非 Django 默认 HTML 错误页。"""

    def _assert_error_format(self, resp):
        self.assertEqual(resp["Content-Type"], "application/json")
        body = resp.json()
        self.assertIn("error_code", body)
        self.assertIn("message", body)
        self.assertIn("details", body)
        return body

    def test_unknown_path_404_json(self):
        resp = self.client.get("/api/v1/no-such-path")
        self.assertEqual(resp.status_code, 404)
        body = self._assert_error_format(resp)
        self.assertEqual(body["error_code"], "NOT_FOUND")

    def test_outside_api_prefix_404_json(self):
        resp = self.client.get("/totally/unknown")
        self.assertEqual(resp.status_code, 404)
        self._assert_error_format(resp)

    def test_method_not_allowed_405_json(self):
        resp = self._post("/api/v1/stats/pending-reviews")
        self.assertEqual(resp.status_code, 405)
        body = self._assert_error_format(resp)
        self.assertEqual(body["error_code"], "METHOD_NOT_ALLOWED")

    def test_business_error_format(self):
        resp = self._post("/api/v1/materials/999/archive")
        self.assertEqual(resp.status_code, 404)
        body = self._assert_error_format(resp)
        self.assertEqual(body["error_code"], "MATERIAL_NOT_FOUND")


class MultiRoleReviewTests(ApiTestCase):
    """多角色审校：content_reviewer 与 compliance_reviewer 均通过才允许批准，
    任一角色驳回即回 draft 且保留全部意见。"""

    def _submit(self):
        material = self._create_material()
        version = self._create_version(material["material_id"])
        vid = version["version_id"]
        self._post(f"/api/v1/versions/{vid}/submit")
        return material, vid

    def test_approve_blocked_without_any_review(self):
        _, vid = self._submit()
        resp = self._post(f"/api/v1/versions/{vid}/approve")
        self.assertEqual(resp.status_code, 409)
        body = resp.json()
        self.assertEqual(body["error_code"], "MISSING_REVIEW_APPROVAL")
        self.assertEqual(
            sorted(body["details"]["missing_roles"]),
            ["compliance_reviewer", "content_reviewer"],
        )

    def test_approve_blocked_with_only_one_role_pass(self):
        _, vid = self._submit()
        self._comment(vid, "content_reviewer", "pass")
        resp = self._post(f"/api/v1/versions/{vid}/approve")
        self.assertEqual(resp.status_code, 409)
        body = resp.json()
        self.assertEqual(body["error_code"], "MISSING_REVIEW_APPROVAL")
        self.assertEqual(body["details"]["missing_roles"], ["compliance_reviewer"])
        self.assertEqual(
            body["details"]["review_status"],
            {"content_reviewer": "pass", "compliance_reviewer": None},
        )

    def test_approve_allowed_with_both_roles_pass(self):
        _, vid = self._submit()
        self._pass_review(vid)
        resp = self._post(f"/api/v1/versions/{vid}/approve")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["version"]["flow_status"], "approved")

    def test_reject_by_content_role_returns_to_draft(self):
        _, vid = self._submit()
        self._comment(vid, "compliance_reviewer", "pass")
        resp = self._comment(vid, "content_reviewer", "reject", "内容有误")
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.json()["version"]["flow_status"], "draft")

        version = MaterialVersion.objects.get(pk=vid)
        self.assertEqual(version.flow_status, "draft")
        # 全部意见历史保留
        self.assertEqual(version.comments.count(), 2)
        self.assertTrue(
            version.comments.filter(
                reviewer_role="content_reviewer", decision="reject"
            ).exists()
        )

    def test_reject_by_compliance_role_returns_to_draft(self):
        _, vid = self._submit()
        self._comment(vid, "content_reviewer", "pass")
        resp = self._comment(vid, "compliance_reviewer", "reject", "合规风险")
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.json()["version"]["flow_status"], "draft")

    def test_resubmit_after_reject_and_approve(self):
        _, vid = self._submit()
        self._comment(vid, "content_reviewer", "reject", "重写")
        self.assertEqual(MaterialVersion.objects.get(pk=vid).flow_status, "draft")

        # 重新送审后双角色通过即可批准（旧意见不影响最新结论）
        self._post(f"/api/v1/versions/{vid}/submit")
        self._pass_review(vid)
        resp = self._post(f"/api/v1/versions/{vid}/approve")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["version"]["flow_status"], "approved")

    def test_invalid_reviewer_role_rejected(self):
        _, vid = self._submit()
        resp = self._comment(vid, "random_role", "pass")
        self.assertEqual(resp.status_code, 400)
        body = resp.json()
        self.assertEqual(body["error_code"], "VALIDATION_ERROR")
        self.assertEqual(
            body["details"]["allowed"],
            ["content_reviewer", "compliance_reviewer"],
        )

    def test_history_shows_latest_dual_role_status(self):
        material, vid = self._submit()
        mid = material["material_id"]
        self._comment(vid, "content_reviewer", "pass")
        self._comment(vid, "compliance_reviewer", "reject", "合规风险")
        # 回到 draft 后重新送审，compliance 改为通过
        self._post(f"/api/v1/versions/{vid}/submit")
        self._comment(vid, "compliance_reviewer", "pass")

        resp = self.client.get(f"/api/v1/materials/{mid}/version-history")
        self.assertEqual(resp.status_code, 200)
        entry = resp.json()["versions"][0]
        self.assertEqual(
            entry["review_status"],
            {"content_reviewer": "pass", "compliance_reviewer": "pass"},
        )
        # 意见历史完整保留（3 条）
        self.assertEqual(MaterialVersion.objects.get(pk=vid).comments.count(), 3)

    def test_draft_version_review_status_is_null(self):
        material = self._create_material()
        self._create_version(material["material_id"])
        resp = self.client.get(
            f"/api/v1/materials/{material['material_id']}/version-history"
        )
        entry = resp.json()["versions"][0]
        self.assertEqual(
            entry["review_status"],
            {"content_reviewer": None, "compliance_reviewer": None},
        )


class PublicationUniquenessTests(ApiTestCase):
    """同一材料始终只有一条 active 发布流水：新发布自动作废旧流水但不删除。"""

    def _publish_version(self, material_id, version_no, scope="all"):
        version = self._create_version(material_id, version_no)
        vid = version["version_id"]
        self._post(f"/api/v1/versions/{vid}/submit")
        self._pass_review(vid)
        self._post(f"/api/v1/versions/{vid}/approve")
        resp = self._post(
            f"/api/v1/versions/{vid}/publish", {"publish_scope": scope}
        )
        assert resp.status_code == 200, resp.content
        return vid

    def test_old_publication_deactivated_not_deleted(self):
        material = self._create_material()
        mid = material["material_id"]
        v1 = self._publish_version(mid, "v1.0")
        v2 = self._publish_version(mid, "v2.0")

        # 旧记录仍在，仅 active 置为 False
        records = PublishRecord.objects.filter(version__material_id=mid).order_by("id")
        self.assertEqual(records.count(), 2)
        self.assertEqual(records[0].version_id, v1)
        self.assertFalse(records[0].active)
        self.assertEqual(records[1].version_id, v2)
        self.assertTrue(records[1].active)
        # 全表至多一条 active
        self.assertEqual(
            PublishRecord.objects.filter(
                version__material_id=mid, active=True
            ).count(),
            1,
        )

    def test_current_publication_returns_new_version_with_full_info(self):
        material = self._create_material()
        mid = material["material_id"]
        self._publish_version(mid, "v1.0")
        v2 = self._publish_version(mid, "v2.0", scope="east_region")

        resp = self.client.get(f"/api/v1/materials/{mid}/current-publication")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()

        # 材料信息
        self.assertEqual(body["material"]["material_code"], "M-001")
        self.assertEqual(body["material"]["business_line"], "sales")
        # 版本号
        self.assertEqual(body["version"]["version_no"], "v2.0")
        self.assertEqual(body["publication"]["version_no"], "v2.0")
        self.assertEqual(body["publication"]["version_id"], v2)
        # 发布时间与发布范围
        self.assertIn("published_at", body["publication"])
        self.assertEqual(body["publication"]["publish_scope"], "east_region")
        self.assertTrue(body["publication"]["active"])
        # 最近一次双角色审校结论
        self.assertEqual(
            body["review_status"],
            {"content_reviewer": "pass", "compliance_reviewer": "pass"},
        )
        self.assertEqual(body["version"]["review_status"], body["review_status"])

    def test_publication_history_queryable(self):
        material = self._create_material()
        mid = material["material_id"]
        self._publish_version(mid, "v1.0")
        self._publish_version(mid, "v2.0")

        resp = self.client.get(f"/api/v1/materials/{mid}/publication-history")
        self.assertEqual(resp.status_code, 200)
        publications = resp.json()["publications"]
        self.assertEqual(len(publications), 2)
        # 新记录在前
        self.assertEqual(publications[0]["version_no"], "v2.0")
        self.assertTrue(publications[0]["active"])
        self.assertEqual(publications[1]["version_no"], "v1.0")
        self.assertFalse(publications[1]["active"])

    def test_publication_history_empty(self):
        material = self._create_material()
        resp = self.client.get(
            f"/api/v1/materials/{material['material_id']}/publication-history"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["publications"], [])

    def test_publication_history_material_not_found(self):
        resp = self.client.get("/api/v1/materials/999/publication-history")
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.json()["error_code"], "MATERIAL_NOT_FOUND")


class BusinessLineStatsTests(ApiTestCase):
    """业务线统计：草稿/待审/已批准未发布按版本计数，有效发布按发布流水，
    归档材料计入归档数但不计入有效发布数。"""

    def _get_stats(self):
        resp = self.client.get("/api/v1/stats/business-lines")
        assert resp.status_code == 200, resp.content
        return {s["business_line"]: s for s in resp.json()["stats"]}

    def _publish(self, material_id, version_no="v1.0"):
        version = self._create_version(material_id, version_no)
        vid = version["version_id"]
        self._post(f"/api/v1/versions/{vid}/submit")
        self._pass_review(vid)
        self._post(f"/api/v1/versions/{vid}/approve")
        self._post(f"/api/v1/versions/{vid}/publish", {"publish_scope": "all"})
        return vid

    def test_empty_stats(self):
        resp = self.client.get("/api/v1/stats/business-lines")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["stats"], [])

    def test_version_status_counts(self):
        # sales: draft 1、under_review 1、approved 1
        m1 = self._create_material("S-1", "sales")
        self._create_version(m1["material_id"], "v-draft")
        m2 = self._create_material("S-2", "sales")
        v = self._create_version(m2["material_id"], "v-review")
        self._post(f"/api/v1/versions/{v['version_id']}/submit")
        m3 = self._create_material("S-3", "sales")
        v = self._create_version(m3["material_id"], "v-approved")
        self._post(f"/api/v1/versions/{v['version_id']}/submit")
        self._pass_review(v["version_id"])
        self._post(f"/api/v1/versions/{v['version_id']}/approve")

        # tech: published+withdrawn 的版本不计入任何积压状态
        m4 = self._create_material("T-1", "tech")
        vid = self._publish(m4["material_id"])
        self._post(
            f"/api/v1/versions/{vid}/withdraw", {"operator_name": "李四"}
        )

        stats = self._get_stats()
        sales = stats["sales"]
        self.assertEqual(sales["draft_count"], 1)
        self.assertEqual(sales["pending_review_count"], 1)
        self.assertEqual(sales["approved_unpublished_count"], 1)
        tech = stats["tech"]
        self.assertEqual(tech["draft_count"], 0)
        self.assertEqual(tech["pending_review_count"], 0)
        self.assertEqual(tech["approved_unpublished_count"], 0)

    def test_active_publication_excludes_archived_and_withdrawn(self):
        # sales M1: 发布且有效
        m1 = self._create_material("S-1", "sales")
        self._publish(m1["material_id"])
        # sales M2: 发布后归档 -> 归档数+1，有效发布不增加
        m2 = self._create_material("S-2", "sales")
        self._publish(m2["material_id"])
        self._post(f"/api/v1/materials/{m2['material_id']}/archive")
        # sales M3: 发布后撤回 -> 无有效发布
        m3 = self._create_material("S-3", "sales")
        vid = self._publish(m3["material_id"])
        self._post(
            f"/api/v1/versions/{vid}/withdraw", {"operator_name": "李四"}
        )

        stats = self._get_stats()
        sales = stats["sales"]
        self.assertEqual(sales["active_published_material_count"], 1)
        self.assertEqual(sales["archived_material_count"], 1)

    def test_last_published_at_from_records(self):
        m1 = self._create_material("S-1", "sales")
        self._publish(m1["material_id"], "v1.0")
        first = PublishRecord.objects.get(version__material_id=m1["material_id"])
        # 再发布 v2.0，last_published_at 应指向较新的流水
        self._publish(m1["material_id"], "v2.0")
        latest = PublishRecord.objects.order_by("-id").first()

        stats = self._get_stats()
        self.assertEqual(
            stats["sales"]["last_published_at"],
            latest.published_at.isoformat(),
        )
        self.assertNotEqual(
            stats["sales"]["last_published_at"],
            first.published_at.isoformat(),
        )
        # 未发布过的业务线为 null
        self._create_material("T-1", "tech")
        stats = self._get_stats()
        self.assertIsNone(stats["tech"]["last_published_at"])
        self.assertEqual(stats["tech"]["archived_material_count"], 0)
        self.assertEqual(stats["tech"]["active_published_material_count"], 0)

    def test_material_without_versions_still_listed(self):
        m = self._create_material("S-9", "sales")
        self._post(f"/api/v1/materials/{m['material_id']}/archive")
        stats = self._get_stats()
        self.assertEqual(
            stats["sales"],
            {
                "business_line": "sales",
                "draft_count": 0,
                "pending_review_count": 0,
                "approved_unpublished_count": 0,
                "active_published_material_count": 0,
                "archived_material_count": 1,
                "last_published_at": None,
            },
        )


class ConsistencyCheckTests(ApiTestCase):
    """一致性自检：检出历史矛盾数据，按材料编号分组返回。"""

    def _check(self):
        resp = self.client.get("/api/v1/consistency-check")
        assert resp.status_code == 200, resp.content
        return resp.json()

    def _check_types(self, body, material_code):
        for entry in body["materials"]:
            if entry["material_code"] == material_code:
                return {i["check_type"] for i in entry["issues"]}
        return set()

    def test_clean_data_is_consistent(self):
        material = self._create_material()
        version = self._create_version(material["material_id"])
        vid = version["version_id"]
        self._post(f"/api/v1/versions/{vid}/submit")
        self._pass_review(vid)
        self._post(f"/api/v1/versions/{vid}/approve")
        self._post(f"/api/v1/versions/{vid}/publish", {"publish_scope": "all"})

        body = self._check()
        self.assertTrue(body["consistent"])
        self.assertEqual(body["issue_count"], 0)
        self.assertEqual(body["materials"], [])

    def test_multiple_active_publications_detected(self):
        material = self._create_material("C-1")
        v1 = self._create_version(material["material_id"], "v1.0")
        v2 = self._create_version(material["material_id"], "v2.0")
        # 用 ORM 直接构造两条 active 流水（模拟历史脏数据）
        PublishRecord.objects.create(
            version_id=v1["version_id"], publish_scope="all", active=True
        )
        PublishRecord.objects.create(
            version_id=v2["version_id"], publish_scope="all", active=True
        )

        body = self._check()
        self.assertFalse(body["consistent"])
        types = self._check_types(body, "C-1")
        self.assertIn("MULTIPLE_ACTIVE_PUBLICATIONS", types)
        # v2 还是 draft，active 流水指向非 published 版本同样被检出
        self.assertIn("PUBLICATION_ON_NON_PUBLISHED", types)

    def test_publication_on_non_published_detected(self):
        material = self._create_material("C-2")
        version = self._create_version(material["material_id"], "v1.0")
        PublishRecord.objects.create(
            version_id=version["version_id"], publish_scope="all", active=True
        )
        body = self._check()
        types = self._check_types(body, "C-2")
        self.assertIn("PUBLICATION_ON_NON_PUBLISHED", types)
        issue = next(
            i
            for e in body["materials"]
            if e["material_code"] == "C-2"
            for i in e["issues"]
            if i["check_type"] == "PUBLICATION_ON_NON_PUBLISHED"
        )
        self.assertEqual(issue["details"]["version_status"], "draft")

    def test_archived_with_under_review_detected(self):
        material = self._create_material("C-3")
        version = self._create_version(material["material_id"], "v1.0")
        self._post(f"/api/v1/versions/{version['version_id']}/submit")
        # 历史遗留：送审中直接归档（绕过服务层规则）
        Material.objects.filter(pk=material["material_id"]).update(archived=True)

        body = self._check()
        types = self._check_types(body, "C-3")
        self.assertIn("ARCHIVED_WITH_UNDER_REVIEW", types)

    def test_approved_without_dual_pass_detected(self):
        material = self._create_material("C-4")
        version = self._create_version(material["material_id"], "v1.0")
        # 历史遗留：无意见直接置为 approved
        MaterialVersion.objects.filter(pk=version["version_id"]).update(
            flow_status="approved"
        )

        body = self._check()
        types = self._check_types(body, "C-4")
        self.assertIn("APPROVED_WITHOUT_DUAL_PASS", types)
        issue = next(
            i
            for e in body["materials"]
            if e["material_code"] == "C-4"
            for i in e["issues"]
            if i["check_type"] == "APPROVED_WITHOUT_DUAL_PASS"
        )
        self.assertEqual(
            sorted(issue["details"]["missing_roles"]),
            ["compliance_reviewer", "content_reviewer"],
        )

    def test_single_role_pass_still_detected(self):
        material = self._create_material("C-5")
        version = self._create_version(material["material_id"], "v1.0")
        ReviewComment.objects.create(
            version_id=version["version_id"],
            reviewer_name="张三",
            reviewer_role="content_reviewer",
            comment_text="ok",
            decision="pass",
        )
        MaterialVersion.objects.filter(pk=version["version_id"]).update(
            flow_status="published"
        )
        body = self._check()
        types = self._check_types(body, "C-5")
        self.assertIn("APPROVED_WITHOUT_DUAL_PASS", types)

    def test_withdrawn_with_active_record_detected(self):
        material = self._create_material("C-6")
        version = self._create_version(material["material_id"], "v1.0")
        vid = version["version_id"]
        self._post(f"/api/v1/versions/{vid}/submit")
        self._pass_review(vid)
        self._post(f"/api/v1/versions/{vid}/approve")
        self._post(f"/api/v1/versions/{vid}/publish", {"publish_scope": "all"})
        self._post(f"/api/v1/versions/{vid}/withdraw", {"operator_name": "李四"})
        # 历史遗留：撤回后流水被错误地重新置为 active
        PublishRecord.objects.filter(version_id=vid).update(active=True)

        body = self._check()
        types = self._check_types(body, "C-6")
        self.assertIn("WITHDRAWN_WITH_ACTIVE_RECORD", types)

    def test_issues_grouped_by_material_code(self):
        # 材料 C-A 与 C-B 各有一个问题，干净材料 C-C 不出现
        ma = self._create_material("C-A")
        va = self._create_version(ma["material_id"], "v1.0")
        PublishRecord.objects.create(
            version_id=va["version_id"], publish_scope="all", active=True
        )
        mb = self._create_material("C-B")
        vb = self._create_version(mb["material_id"], "v1.0")
        MaterialVersion.objects.filter(pk=vb["version_id"]).update(
            flow_status="approved"
        )
        self._create_material("C-C")

        body = self._check()
        codes = [e["material_code"] for e in body["materials"]]
        self.assertEqual(codes, ["C-A", "C-B"])
        self.assertEqual(body["issue_count"], 2)
        for entry in body["materials"]:
            for issue in entry["issues"]:
                self.assertIn("check_type", issue)
                self.assertIn("message", issue)
                self.assertIn("details", issue)

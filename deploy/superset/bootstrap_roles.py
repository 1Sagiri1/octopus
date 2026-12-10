#!/usr/bin/env python3
"""Idempotent Superset RBAC bootstrap for Octopus three-tier roles.

Creates:
1. BI_Admin role (cloned from Alpha, without user/role administration) + demo user `bi_admin`
2. Business_Viewer role (strictly read-only published dashboard viewing + CSV export;
   NO SQL Lab, NO Chart/Dataset/Dashboard editing) + demo user `viewer_demo`
3. Grants `Business_Viewer` access ONLY to Dashboard #2 (if present), leaving Dashboard #3 isolated.

Run inside container:
    docker exec octopus-superset-app /app/.venv/bin/python /app/pythonpath/bootstrap_roles.py
"""

from superset.app import create_app

VIEWER_ALLOWED_PERMS = {
    ("can_read", "Dashboard"),
    ("can_read", "Chart"),
    ("can_read", "Dataset"),
    ("can_read", "Explore"),
    ("can_explore_json", "Superset"),
    ("can_csv", "Superset"),
    ("can_dashboard", "Superset"),
    ("can_read", "DashboardFilterStateRestApi"),
    ("can_write", "DashboardFilterStateRestApi"),
    ("can_read", "DashboardPermalinkRestApi"),
    ("can_read", "EmbeddedDashboardRestApi"),
    ("can_this_form_get", "UserInfoEditView"),
    ("can_this_form_post", "UserInfoEditView"),
    ("menu_access", "Dashboards"),
}

BI_ADMIN_BLOCKED_VIEWS = {
    "UserDBModelView",
    "RoleModelView",
    "PermissionModelView",
    "ViewMenuModelView",
    "PermissionViewModelView",
    "Security",
}


def main() -> None:
    app = create_app()
    with app.app_context():
        from superset import db, security_manager
        from superset.models.dashboard import Dashboard

        # 1. Create / refresh BI_Admin role (Alpha + sql_lab permissions, without User/Role admin)
        alpha = security_manager.find_role("Alpha")
        sqllab_role = security_manager.find_role("sql_lab")
        bi_role = security_manager.find_role("BI_Admin") or security_manager.add_role("BI_Admin")
        combined_pvs = []
        seen_pv_ids = set()
        for src_role in (alpha, sqllab_role):
            if not src_role:
                continue
            for pv in src_role.permissions:
                if pv.id in seen_pv_ids:
                    continue
                if pv.view_menu and pv.view_menu.name in BI_ADMIN_BLOCKED_VIEWS:
                    continue
                seen_pv_ids.add(pv.id)
                combined_pvs.append(pv)
        bi_role.permissions = combined_pvs

        # 2. Create / refresh strictly minimal Business_Viewer role
        viewer_role = security_manager.find_role("Business_Viewer") or security_manager.add_role(
            "Business_Viewer"
        )
        viewer_pvs = []
        for perm_name, view_name in VIEWER_ALLOWED_PERMS:
            pv = security_manager.find_permission_view_menu(perm_name, view_name)
            if pv:
                viewer_pvs.append(pv)
        viewer_role.permissions = viewer_pvs

        # 3. Ensure demo accounts exist
        if not security_manager.find_user(username="bi_admin"):
            security_manager.add_user(
                username="bi_admin",
                first_name="BI",
                last_name="Admin",
                email="bi_admin@example.com",
                role=bi_role,
                password="bi_admin123",
            )
        if not security_manager.find_user(username="viewer_demo"):
            security_manager.add_user(
                username="viewer_demo",
                first_name="Business",
                last_name="Viewer",
                email="viewer@example.com",
                role=viewer_role,
                password="viewer123",
            )

        # 4. Bind Business_Viewer ONLY to Dashboard #2 (if exists) for RBAC isolation verification
        dash2 = db.session.query(Dashboard).filter(Dashboard.id == 2).first()
        if dash2:
            if viewer_role not in dash2.roles:
                dash2.roles.append(viewer_role)
            if bi_role not in dash2.roles:
                dash2.roles.append(bi_role)

        db.session.commit()
        print(
            f"BOOTSTRAP_OK: BI_Admin({len(bi_role.permissions)} perms), "
            f"Business_Viewer({len(viewer_role.permissions)} perms), "
            f"dash2_roles={[r.name for r in (dash2.roles if dash2 else [])]}"
        )


if __name__ == "__main__":
    main()

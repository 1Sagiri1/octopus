import { useCallback, useEffect, useState } from 'react';
import {
  Alert,
  Badge,
  Button,
  Card,
  Drawer,
  Input,
  Popconfirm,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from 'antd';
import {
  CheckCircleOutlined,
  CloudUploadOutlined,
  HistoryOutlined,
  RadarChartOutlined,
  RollbackOutlined,
  SafetyCertificateOutlined,
  StopOutlined,
  SyncOutlined,
} from '@ant-design/icons';
import { getSavedAuthToken, getSavedSupersetUrl } from '../api/auth';
import {
  governanceApi,
  type GovernedDashboard,
  type GovernedDashboardDetail,
  type PrepublishCheckReport,
} from '../api/phase3';

const { Text } = Typography;

export function GovernancePanel() {
  const [msgApi, contextHolder] = message.useMessage();
  const [supersetUrl, setSupersetUrl] = useState(getSavedSupersetUrl());
  const [supersetToken, setSupersetToken] = useState(getSavedAuthToken());

  const [dashboards, setDashboards] = useState<GovernedDashboard[]>([]);
  const [loading, setLoading] = useState(false);

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [selectedDetail, setSelectedDetail] = useState<GovernedDashboardDetail | null>(null);
  const [checkReport, setCheckReport] = useState<PrepublishCheckReport | null>(null);
  const [actionLoading, setActionLoading] = useState(false);

  const loadDashboards = useCallback(async () => {
    setLoading(true);
    try {
      const list = await governanceApi.listDashboards();
      setDashboards(list);
    } catch (err) {
      msgApi.error(`加载治理列表失败: ${(err as Error).message}`);
    } finally {
      setLoading(false);
    }
  }, [msgApi]);

  useEffect(() => {
    loadDashboards();
  }, [loadDashboards]);

  const requireToken = () => {
    if (!supersetToken.trim()) {
      msgApi.warning('请先填入个人 Superset Access Token（透传执行，不在服务端存储）');
      return false;
    }
    return true;
  };

  const openDetail = async (dashboardId: number) => {
    setDrawerOpen(true);
    setCheckReport(null);
    try {
      const detail = await governanceApi.getDashboardDetail(dashboardId);
      setSelectedDetail(detail);
    } catch (err) {
      msgApi.error((err as Error).message);
    }
  };

  const handleSyncDashboards = async () => {
    if (!requireToken()) return;
    setLoading(true);
    try {
      const res = await governanceApi.syncDashboards(supersetToken, supersetUrl);
      msgApi.success(`已同步 ${res.synced} 个 Superset 看板`);
      await loadDashboards();
    } catch (err) {
      msgApi.error((err as Error).message);
    } finally {
      setLoading(false);
    }
  };

  const handleScanDrift = async () => {
    setLoading(true);
    try {
      const res = await governanceApi.scanDrift();
      if (res.drifted_count > 0) {
        msgApi.warning(
          `巡检完成：${res.checked_published_dashboards} 个已发布看板中发现 ${res.drifted_count} 个存在 Metadata Drift（仅告警，未自动下线）`,
        );
      } else {
        msgApi.success(`巡检完成：${res.checked_published_dashboards} 个已发布看板均无漂移`);
      }
      await loadDashboards();
    } catch (err) {
      msgApi.error((err as Error).message);
    } finally {
      setLoading(false);
    }
  };

  const handleRunCheck = async (dashboardId: number) => {
    if (!requireToken()) return;
    setActionLoading(true);
    try {
      const rep = await governanceApi.prepublishCheck(dashboardId, supersetToken, supersetUrl);
      setCheckReport(rep);
      if (rep.passed) {
        msgApi.success(`6 项体检通过（告警 ${rep.warnings} 项）`);
      } else {
        msgApi.error(`体检未通过：存在 ${rep.blocking_errors} 项阻断性错误`);
      }
      await openDetail(dashboardId);
      setCheckReport(rep);
      await loadDashboards();
    } catch (err) {
      msgApi.error((err as Error).message);
    } finally {
      setActionLoading(false);
    }
  };

  const handlePublish = async (dashboardId: number) => {
    if (!requireToken()) return;
    setActionLoading(true);
    try {
      const res = await governanceApi.publish(dashboardId, supersetToken, supersetUrl, true);
      msgApi.success(`发布成功！已固化不可变版本 v${res.version_number} (Release #${res.release_id})`);
      await openDetail(dashboardId);
      await loadDashboards();
    } catch (err) {
      msgApi.error(`发布被拦截: ${(err as Error).message}`);
    } finally {
      setActionLoading(false);
    }
  };

  const handleOffline = async (dashboardId: number) => {
    if (!requireToken()) return;
    setActionLoading(true);
    try {
      await governanceApi.offline(dashboardId, supersetToken, supersetUrl);
      msgApi.success('看板已下线（Superset 对业务人员立即不可见，历史与血缘已保留）');
      await openDetail(dashboardId);
      await loadDashboards();
    } catch (err) {
      msgApi.error((err as Error).message);
    } finally {
      setActionLoading(false);
    }
  };

  const handleRollback = async (dashboardId: number, releaseId: number) => {
    if (!requireToken()) return;
    setActionLoading(true);
    try {
      const res = await governanceApi.rollback(dashboardId, releaseId, supersetToken, supersetUrl);
      msgApi.success(`回滚成功！已生成新版本 v${res.new_version_number}`);
      await openDetail(dashboardId);
      await loadDashboards();
    } catch (err) {
      msgApi.error(`回滚中止: ${(err as Error).message}`);
    } finally {
      setActionLoading(false);
    }
  };

  const renderStateTag = (state: GovernedDashboard['state']) => {
    if (state === 'published') return <Tag color="success">Published · 已发布</Tag>;
    if (state === 'offline') return <Tag color="default">Offline · 已下线</Tag>;
    return <Tag color="processing">Draft · 草稿</Tag>;
  };

  const renderDriftBadge = (drift: GovernedDashboard['drift_status']) => {
    if (drift === 'drifted') return <Badge status="error" text="Drifted（字段漂移告警）" />;
    if (drift === 'bypassed') return <Badge status="warning" text="绕过流程直接发布" />;
    return <Badge status="success" text="Clean" />;
  };

  return (
    <Space direction="vertical" size={20} style={{ width: '100%' }}>
      {contextHolder}
      <Card
        className="soft-card"
        bordered={false}
        title={
          <Space>
            <SafetyCertificateOutlined style={{ color: '#4f46e5' }} />
            Dashboard 三态发布治理与漂移巡检
          </Space>
        }
      >
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          <Input
            className="mono"
            style={{ width: 260 }}
            placeholder="Superset URL"
            value={supersetUrl}
            onChange={(e) => setSupersetUrl(e.target.value)}
          />
          <Input.Password
            className="mono"
            style={{ flex: 1, minWidth: 260 }}
            placeholder="粘贴个人 Superset Access Token（用于同步/体检/发布/下线/回滚）"
            value={supersetToken}
            onChange={(e) => setSupersetToken(e.target.value)}
          />
          <Button type="primary" icon={<SyncOutlined />} loading={loading} onClick={handleSyncDashboards}>
            从 Superset 同步看板
          </Button>
          <Button icon={<RadarChartOutlined />} loading={loading} onClick={handleScanDrift}>
            全量漂移巡检
          </Button>
        </div>
      </Card>

      <Card className="soft-card" bordered={false} title="看板治理总览（点击行展开 6 项体检、版本历史与 dbt 血缘）">
        <Table
          rowKey="superset_dashboard_id"
          loading={loading}
          dataSource={dashboards}
          pagination={{ pageSize: 12 }}
          onRow={(record) => ({
            onClick: () => openDetail(record.superset_dashboard_id),
            style: { cursor: 'pointer' },
          })}
          columns={[
            {
              title: 'ID',
              dataIndex: 'superset_dashboard_id',
              width: 80,
              render: (id: number) => <Text className="mono">#{id}</Text>,
            },
            {
              title: 'Dashboard 名称',
              dataIndex: 'title',
              render: (t: string) => <Text strong>{t}</Text>,
            },
            {
              title: '治理三态',
              dataIndex: 'state',
              width: 160,
              render: renderStateTag,
            },
            {
              title: '健康 / 漂移状态',
              dataIndex: 'drift_status',
              width: 210,
              render: renderDriftBadge,
            },
            {
              title: '发布版本数',
              dataIndex: 'release_count',
              width: 110,
              align: 'right',
            },
            {
              title: '关联 dbt 模型',
              dataIndex: 'model_ref_count',
              width: 130,
              align: 'right',
            },
            {
              title: '更新时间',
              dataIndex: 'updated_at',
              width: 180,
              render: (v: string) => new Date(v).toLocaleString(),
            },
          ]}
        />
      </Card>

      <Drawer
        title={
          selectedDetail ? (
            <Space>
              <span className="mono">#{selectedDetail.superset_dashboard_id}</span>
              <span>{selectedDetail.title}</span>
              {renderStateTag(selectedDetail.state)}
            </Space>
          ) : (
            '看板治理详情'
          )
        }
        width={920}
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
      >
        {selectedDetail && (
          <Space direction="vertical" size={20} style={{ width: '100%' }}>
            {selectedDetail.drift_status !== 'clean' && selectedDetail.drift_details_json.length > 0 && (
              <Alert
                type={selectedDetail.drift_status === 'drifted' ? 'error' : 'warning'}
                showIcon
                message={
                  selectedDetail.drift_status === 'drifted'
                    ? '检测到破坏性 Metadata Drift（生产看板未被自动下线，请人工核查）'
                    : '检测到绕过 Octopus 流程直接发布'
                }
                description={
                  <ul style={{ margin: '6px 0 0 18px', padding: 0 }}>
                    {selectedDetail.drift_details_json.map((d, idx) => (
                      <li key={idx}>{d.message}</li>
                    ))}
                  </ul>
                }
              />
            )}

            <Space wrap>
              <Button
                icon={<CheckCircleOutlined />}
                loading={actionLoading}
                onClick={() => handleRunCheck(selectedDetail.superset_dashboard_id)}
              >
                运行 6 项发布前体检
              </Button>
              <Button
                type="primary"
                icon={<CloudUploadOutlined />}
                loading={actionLoading}
                onClick={() => handlePublish(selectedDetail.superset_dashboard_id)}
              >
                体检并发布（生成不可变版本）
              </Button>
              <Popconfirm
                title="确认下线该看板？"
                description="下线后将立刻在 Superset 隐藏（published=false），普通业务人员不可见，历史版本和血缘会完整保留。"
                okText="确认下线"
                okButtonProps={{ danger: true }}
                cancelText="取消"
                onConfirm={() => handleOffline(selectedDetail.superset_dashboard_id)}
              >
                <Button danger icon={<StopOutlined />} loading={actionLoading}>
                  下线看板 (Offline)
                </Button>
              </Popconfirm>
            </Space>

            {checkReport && (
              <Card size="small" title="6 项发布前体检报告 (Pre-publish Check)" style={{ borderRadius: 12 }}>
                <Table
                  rowKey="id"
                  size="small"
                  pagination={false}
                  dataSource={checkReport.checks}
                  columns={[
                    { title: '检查项', dataIndex: 'name', width: 180 },
                    {
                      title: '结果',
                      dataIndex: 'status',
                      width: 90,
                      render: (s: string) =>
                        s === 'pass' ? (
                          <Tag color="success">通过</Tag>
                        ) : s === 'warn' ? (
                          <Tag color="warning">告警</Tag>
                        ) : (
                          <Tag color="error">阻断</Tag>
                        ),
                    },
                    { title: '详情', dataIndex: 'message' },
                  ]}
                />
              </Card>
            )}

            <Card size="small" title="看板 → 图表 → dbt Data Model 血缘追溯" style={{ borderRadius: 12 }}>
              <Table
                rowKey="id"
                size="small"
                pagination={false}
                dataSource={selectedDetail.model_refs}
                columns={[
                  {
                    title: 'Chart ID',
                    dataIndex: 'superset_chart_id',
                    width: 90,
                    render: (v: number | null) => (v ? `#${v}` : '—'),
                  },
                  {
                    title: 'Dataset ID',
                    dataIndex: 'superset_dataset_id',
                    width: 100,
                    render: (v: number | null) => (v ? `#${v}` : '—'),
                  },
                  {
                    title: '关联方式',
                    dataIndex: 'ref_type',
                    width: 150,
                    render: (v: string) =>
                      v === 'physical_mapping' ? (
                        <Tag color="blue">标准 1:1 映射</Tag>
                      ) : (
                        <Tag color="orange">Ad-hoc SQL (临时口径)</Tag>
                      ),
                  },
                  {
                    title: 'dbt Data Model',
                    dataIndex: 'model_unique_id',
                    render: (v: string) => <Text className="mono">{v}</Text>,
                  },
                  { title: '说明', dataIndex: 'note' },
                ]}
              />
            </Card>

            <Card
              size="small"
              title={
                <Space>
                  <HistoryOutlined /> 不可变发布版本历史 (Dashboard Releases)
                </Space>
              }
              style={{ borderRadius: 12 }}
            >
              <Table
                rowKey="id"
                size="small"
                pagination={false}
                dataSource={selectedDetail.releases}
                columns={[
                  {
                    title: '版本',
                    dataIndex: 'version_number',
                    width: 100,
                    render: (v: number, r) => (
                      <Space>
                        <Text className="mono" strong>
                          v{v}
                        </Text>
                        {selectedDetail.current_release_id === r.id && <Tag color="processing">当前</Tag>}
                      </Space>
                    ),
                  },
                  {
                    title: '动作',
                    dataIndex: 'action',
                    width: 100,
                    render: (a: string) => (
                      <Tag color={a === 'rollback' ? 'purple' : 'green'}>{a}</Tag>
                    ),
                  },
                  {
                    title: '绑定 dbt Snapshot',
                    dataIndex: 'bound_snapshot_id',
                    width: 140,
                    render: (v: number | null) => (v ? `#${v}` : '—'),
                  },
                  { title: '操作人', dataIndex: 'created_by', width: 110 },
                  {
                    title: '时间',
                    dataIndex: 'created_at',
                    render: (v: string) => new Date(v).toLocaleString(),
                  },
                  {
                    title: '操作',
                    width: 110,
                    render: (_: unknown, r) => (
                      <Popconfirm
                        title={`确认回滚到版本 v${r.version_number}？`}
                        description="回滚前会自动校验关联图表与 Dataset 存在性，恢复后将生成一条新的 rollback 版本记录。"
                        okText="确认回滚"
                        cancelText="取消"
                        onConfirm={() => handleRollback(selectedDetail.superset_dashboard_id, r.id)}
                      >
                        <Button size="small" icon={<RollbackOutlined />} loading={actionLoading}>
                          回滚
                        </Button>
                      </Popconfirm>
                    ),
                  },
                ]}
              />
            </Card>
          </Space>
        )}
      </Drawer>
    </Space>
  );
}

import { useCallback, useEffect, useState } from 'react';
import {
  Alert,
  Badge,
  Button,
  Card,
  Col,
  ConfigProvider,
  Descriptions,
  Drawer,
  Empty,
  Form,
  Input,
  InputNumber,
  Layout,
  Modal,
  Popconfirm,
  Progress,
  Row,
  Select,
  Space,
  Statistic,
  Table,
  Tabs,
  Tag,
  Typography,
  Upload,
  message,
} from 'antd';
import type { UploadFile } from 'antd';
import {
  ApartmentOutlined,
  AppstoreOutlined,
  AuditOutlined,
  BranchesOutlined,
  CloudUploadOutlined,
  DatabaseOutlined,
  DeleteOutlined,
  FolderOpenOutlined,
  InboxOutlined,
  LinkOutlined,
  LoginOutlined,
  LogoutOutlined,
  PlusOutlined,
  RobotOutlined,
  SafetyCertificateOutlined,
  SearchOutlined,
  SettingOutlined,
  SyncOutlined,
  UserOutlined,
} from '@ant-design/icons';
import {
  authApi,
  clearAuthSession,
  getSavedSupersetUrl,
  gitSyncApi,
  saveAuthSession,
  type AuthUser,
} from './api/auth';
import {
  dbtApi,
  type CatalogOverview,
  type DbtProject,
  type LayerRule,
  type LineageGraph,
  type ModelDetail,
  type ModelSummary,
  type SnapshotSummary,
} from './api/dbt';
import { AuditLogPanel } from './components/AuditLogPanel';
import { BusinessPortalPanel } from './components/BusinessPortalPanel';
import { GovernancePanel } from './components/GovernancePanel';
import { LineageView } from './components/LineageView';
import { McpAccessPanel } from './components/McpAccessPanel';
import { SupersetMappingPanel } from './components/SupersetMappingPanel';

const { Header, Content } = Layout;
const { Title, Text } = Typography;
const { Dragger } = Upload;

const LAYER_COLORS: Record<string, string> = {
  ADS: 'purple',
  DWS: 'blue',
  DIM: 'cyan',
  DWD: 'geekblue',
  ODS: 'orange',
  Unclassified: 'default',
};

export function App() {
  const [msgApi, contextHolder] = message.useMessage();
  const [projects, setProjects] = useState<DbtProject[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | null>(null);
  const [activeTab, setActiveTab] = useState('catalog');

  const [overview, setOverview] = useState<CatalogOverview | null>(null);
  const [models, setModels] = useState<ModelSummary[]>([]);
  const [snapshots, setSnapshots] = useState<SnapshotSummary[]>([]);
  const [layerRules, setLayerRules] = useState<LayerRule[]>([]);

  const [searchQuery, setSearchQuery] = useState('');
  const [selectedLayer, setSelectedLayer] = useState<string | undefined>();
  const [selectedDomain, setSelectedDomain] = useState<string | undefined>();
  const [loadingModels, setLoadingModels] = useState(false);

  const [detailOpen, setDetailOpen] = useState(false);
  const [modelDetail, setModelDetail] = useState<ModelDetail | null>(null);
  const [lineage, setLineage] = useState<LineageGraph | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [createForm] = Form.useForm();
  const [bindForm] = Form.useForm();
  const [ruleForm] = Form.useForm();

  const [pendingFiles, setPendingFiles] = useState<UploadFile[]>([]);
  const [commitHash, setCommitHash] = useState('');
  const [uploading, setUploading] = useState(false);
  const [localPathInput, setLocalPathInput] = useState('');
  const [syncingLocal, setSyncingLocal] = useState(false);
  const [savingPath, setSavingPath] = useState(false);

  const [currentUser, setCurrentUser] = useState<AuthUser | null>(null);
  const [loginModalOpen, setLoginModalOpen] = useState(false);
  const [loginForm] = Form.useForm();
  const [loggingIn, setLoggingIn] = useState(false);

  const [gitForm] = Form.useForm();
  const [syncingGit, setSyncingGit] = useState(false);

  const loadProjects = useCallback(async () => {
    try {
      const list = await dbtApi.listProjects();
      setProjects(list);
      if (list.length > 0 && !selectedProjectId) {
        setSelectedProjectId(list[0].id);
      }
    } catch (err) {
      msgApi.error(`加载项目失败: ${(err as Error).message}`);
    }
  }, [msgApi, selectedProjectId]);

  const loadProjectData = useCallback(async (pid: number) => {
    setLoadingModels(true);
    try {
      const [snaps, rules] = await Promise.all([
        dbtApi.listSnapshots(pid),
        dbtApi.getLayerRules(pid),
      ]);
      setSnapshots(snaps);
      setLayerRules(rules);

      try {
        const ov = await dbtApi.getOverview(pid);
        setOverview(ov);
        const list = await dbtApi.listModels(pid, {
          q: searchQuery || undefined,
          layer: selectedLayer,
          domain: selectedDomain,
        });
        setModels(list);
      } catch {
        setOverview(null);
        setModels([]);
      }
    } catch (err) {
      msgApi.error(`加载元数据失败: ${(err as Error).message}`);
    } finally {
      setLoadingModels(false);
    }
  }, [msgApi, searchQuery, selectedDomain, selectedLayer]);

  useEffect(() => {
    authApi
      .me()
      .then((me) => setCurrentUser(me))
      .catch(() => setCurrentUser(null));
  }, []);

  useEffect(() => {
    if (currentUser?.role_tier !== 'viewer') {
      loadProjects();
    }
  }, [loadProjects, currentUser?.role_tier]);

  useEffect(() => {
    if (selectedProjectId) {
      loadProjectData(selectedProjectId);
    }
  }, [selectedProjectId, loadProjectData]);

  const openModelDetail = async (uniqueId: string) => {
    if (!selectedProjectId) return;
    setDetailOpen(true);
    setLoadingDetail(true);
    try {
      const [detail, lin] = await Promise.all([
        dbtApi.getModelDetail(selectedProjectId, uniqueId),
        dbtApi.getModelLineage(selectedProjectId, uniqueId, 3),
      ]);
      setModelDetail(detail);
      setLineage(lin);
      bindForm.setFieldsValue({
        superset_dataset_id: detail.mapping?.superset_dataset_id ?? undefined,
        superset_table_name: detail.mapping?.superset_table_name || detail.relation_fqn || detail.name,
      });
    } catch (err) {
      msgApi.error(`加载模型详情失败: ${(err as Error).message}`);
    } finally {
      setLoadingDetail(false);
    }
  };

  const handleCreateProject = async () => {
    try {
      const values = await createForm.validateFields();
      const created = await dbtApi.createProject(values);
      msgApi.success(`已创建 dbt 项目「${created.name}」`);
      setCreateModalOpen(false);
      createForm.resetFields();
      setSelectedProjectId(created.id);
      await loadProjects();
      setActiveTab('sync');
    } catch (err) {
      if ((err as Error).message) {
        msgApi.error((err as Error).message);
      }
    }
  };

  const handleDeleteProject = async (pid: number) => {
    try {
      await dbtApi.deleteProject(pid);
      msgApi.success('项目已删除');
      setSelectedProjectId(null);
      setOverview(null);
      setModels([]);
      await loadProjects();
    } catch (err) {
      msgApi.error((err as Error).message);
    }
  };

  const handleUpload = async () => {
    if (!selectedProjectId) {
      msgApi.warning('请先创建或选择一个 dbt 项目');
      return;
    }
    const rawFiles = pendingFiles
      .map((f) => f.originFileObj)
      .filter((f): f is NonNullable<UploadFile['originFileObj']> => Boolean(f));
    if (rawFiles.length === 0) {
      msgApi.warning('请先拖入 manifest.json、catalog.json、schema.yml 或 ZIP 包');
      return;
    }
    setUploading(true);
    try {
      const snap = await dbtApi.uploadArtifacts(
        selectedProjectId,
        rawFiles,
        commitHash.trim() || undefined,
      );
      if (snap.status === 'ready') {
        msgApi.success(
          `同步成功（Snapshot #${snap.id}）：解析 ${snap.stats_json.model_count ?? 0} 个模型、${snap.stats_json.column_count ?? 0} 个字段`,
        );
        setPendingFiles([]);
        setCommitHash('');
        setActiveTab('catalog');
      } else {
        msgApi.warning('同步失败，已保留原活跃快照，请检查解析错误明细');
      }
      await loadProjects();
      await loadProjectData(selectedProjectId);
    } catch (err) {
      msgApi.error(`导入失败: ${(err as Error).message}`);
    } finally {
      setUploading(false);
    }
  };

  const handleBindMapping = async () => {
    if (!selectedProjectId || !modelDetail) return;
    try {
      const vals = await bindForm.validateFields();
      await dbtApi.bindMapping(selectedProjectId, modelDetail.unique_id, vals);
      msgApi.success('已绑定 Superset Physical Dataset');
      await openModelDetail(modelDetail.unique_id);
      await loadProjectData(selectedProjectId);
    } catch (err) {
      if ((err as Error).message) msgApi.error((err as Error).message);
    }
  };

  const handleAddLayerRule = async () => {
    if (!selectedProjectId) return;
    try {
      const vals = await ruleForm.validateFields();
      const nextRules = [...layerRules, vals];
      const saved = await dbtApi.putLayerRules(selectedProjectId, nextRules);
      setLayerRules(saved);
      ruleForm.resetFields();
      msgApi.success('已更新分层规则（下次同步时生效）');
    } catch (err) {
      if ((err as Error).message) msgApi.error((err as Error).message);
    }
  };

  const handleLogin = async () => {
    try {
      const vals = await loginForm.validateFields();
      setLoggingIn(true);
      const res = await authApi.login(vals);
      saveAuthSession(res.access_token, res.superset_url);
      setCurrentUser(res.user);
      setLoginModalOpen(false);
      loginForm.resetFields(['password']);
      msgApi.success(`已登录：${res.user.username}（${res.user.role_tier}）`);
      if (res.user.role_tier !== 'viewer') {
        await loadProjects();
      }
    } catch (err) {
      if ((err as Error).message) msgApi.error((err as Error).message);
    } finally {
      setLoggingIn(false);
    }
  };

  const handleLogout = () => {
    clearAuthSession();
    setCurrentUser(null);
    msgApi.info('已退出登录');
  };

  const handleGitSync = async (saveFirst: boolean) => {
    if (!selectedProjectId) return;
    try {
      const vals = await gitForm.validateFields();
      setSyncingGit(true);
      if (saveFirst) {
        await gitSyncApi.saveConfig(selectedProjectId, vals);
        msgApi.success('已加密保存 Git 仓库配置');
      }
      await gitSyncApi.syncNow(selectedProjectId, saveFirst ? undefined : vals);
      msgApi.success('Git 只读拉取与解析同步完成');
      setActiveTab('catalog');
      await loadProjects();
      await loadProjectData(selectedProjectId);
    } catch (err) {
      if ((err as Error).message) msgApi.error((err as Error).message);
    } finally {
      setSyncingGit(false);
    }
  };

  const selectedProject = projects.find((p) => p.id === selectedProjectId) ?? null;

  useEffect(() => {
    setLocalPathInput(selectedProject?.local_path ?? '');
  }, [selectedProject?.id, selectedProject?.local_path]);

  const handleSaveLocalPath = async () => {
    if (!selectedProjectId) return;
    setSavingPath(true);
    try {
      await dbtApi.updateProject(selectedProjectId, {
        connector_type: 'local_ro',
        local_path: localPathInput.trim() || null,
      });
      msgApi.success('已保存服务器本地目录路径');
      await loadProjects();
    } catch (err) {
      msgApi.error(`保存失败: ${(err as Error).message}`);
    } finally {
      setSavingPath(false);
    }
  };

  const handleSyncLocal = async () => {
    if (!selectedProjectId) return;
    if (!localPathInput.trim()) {
      msgApi.warning('请先填写服务器上的 dbt 项目绝对路径');
      return;
    }
    setSyncingLocal(true);
    try {
      await dbtApi.updateProject(selectedProjectId, {
        connector_type: 'local_ro',
        local_path: localPathInput.trim(),
      });
      const snap = await dbtApi.syncLocalDirectory(selectedProjectId, localPathInput.trim());
      if (snap.status === 'ready') {
        msgApi.success(
          `本地扫描同步成功（Snapshot #${snap.id}）：解析 ${snap.stats_json.model_count ?? 0} 个模型、${snap.stats_json.column_count ?? 0} 个字段`,
        );
        setActiveTab('catalog');
      } else {
        msgApi.warning('本地扫描失败，已保留原活跃快照，请检查解析错误明细');
      }
      await loadProjects();
      await loadProjectData(selectedProjectId);
    } catch (err) {
      msgApi.error(`扫描失败: ${(err as Error).message}`);
    } finally {
      setSyncingLocal(false);
    }
  };

  return (
    <ConfigProvider
      theme={{
        token: {
          colorPrimary: '#4f46e5',
          borderRadius: 10,
          colorBgLayout: '#f5f7fa',
        },
      }}
    >
      {contextHolder}
      <Layout style={{ minHeight: '100vh' }}>
        <Header
          style={{
            background: '#ffffff',
            borderBottom: '1px solid rgba(15, 23, 42, 0.07)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '0 28px',
            height: 64,
          }}
        >
          <Space size={12}>
            <DatabaseOutlined style={{ fontSize: 22, color: '#4f46e5' }} />
            <Title level={4} style={{ margin: 0, fontWeight: 650 }}>
              Octopus
            </Title>
            <Tag color="geekblue" style={{ borderRadius: 999 }}>
              Phase 3 · MySQL dbt + Superset 治理工作台
            </Tag>
          </Space>

          <Space size={12}>
            {currentUser?.role_tier !== 'viewer' && (
              <>
                <Select
                  style={{ width: 240 }}
                  placeholder="选择 dbt 项目"
                  value={selectedProjectId ?? undefined}
                  onChange={(val) => {
                    setSelectedProjectId(val);
                    setSelectedLayer(undefined);
                    setSelectedDomain(undefined);
                  }}
                  options={projects.map((p) => ({
                    value: p.id,
                    label: `${p.name} (${p.adapter_type})`,
                  }))}
                />
                <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateModalOpen(true)}>
                  新建 dbt 项目
                </Button>
              </>
            )}
            {currentUser ? (
              <Space size={8}>
                <Tag icon={<UserOutlined />} color={currentUser.role_tier === 'viewer' ? 'green' : 'purple'}>
                  {currentUser.username} · {currentUser.role_tier}
                </Tag>
                <Button icon={<LogoutOutlined />} onClick={handleLogout}>
                  切换账号
                </Button>
              </Space>
            ) : (
              <Button icon={<LoginOutlined />} onClick={() => setLoginModalOpen(true)}>
                登录 Superset
              </Button>
            )}
          </Space>
        </Header>

        <Content style={{ padding: '24px 28px', maxWidth: 1440, width: '100%', margin: '0 auto' }}>
          {currentUser?.role_tier === 'viewer' ? (
            <BusinessPortalPanel />
          ) : !selectedProject ? (
            <Card className="soft-card" style={{ textAlign: 'center', padding: '56px 24px' }}>
              <Empty description="尚未配置任何 dbt 数仓项目" />
              <Button
                type="primary"
                size="large"
                icon={<PlusOutlined />}
                style={{ marginTop: 16 }}
                onClick={() => setCreateModalOpen(true)}
              >
                创建第一个 dbt 项目
              </Button>
            </Card>
          ) : (
            <Tabs
              activeKey={activeTab}
              onChange={setActiveTab}
              size="large"
              items={[
                {
                  key: 'catalog',
                  label: (
                    <span>
                      <ApartmentOutlined /> 数仓浏览器
                    </span>
                  ),
                  children: (
                    <Space direction="vertical" size={20} style={{ width: '100%' }}>
                      {overview ? (
                        <Row gutter={16}>
                          <Col xs={12} md={6}>
                            <Card className="soft-card" bordered={false}>
                              <Statistic title="数仓模型 (Data Models)" value={overview.model_count} />
                            </Card>
                          </Col>
                          <Col xs={12} md={6}>
                            <Card className="soft-card" bordered={false}>
                              <Statistic title="字段总数" value={overview.column_count} />
                            </Card>
                          </Col>
                          <Col xs={12} md={6}>
                            <Card className="soft-card" bordered={false}>
                              <div style={{ color: '#64748b', fontSize: 13, marginBottom: 8 }}>模型文档覆盖率</div>
                              <Progress percent={Math.round(overview.model_doc_coverage * 100)} strokeColor="#4f46e5" />
                            </Card>
                          </Col>
                          <Col xs={12} md={6}>
                            <Card className="soft-card" bordered={false}>
                              <div style={{ color: '#64748b', fontSize: 13, marginBottom: 8 }}>字段文档覆盖率</div>
                              <Progress percent={Math.round(overview.column_doc_coverage * 100)} strokeColor="#0ea5e9" />
                            </Card>
                          </Col>
                        </Row>
                      ) : (
                        <Alert
                          type="info"
                          showIcon
                          message="该项目尚无活跃元数据快照"
                          description="请切换到「项目与文件导入」标签页，拖入 manifest.json、catalog.json、schema.yml 或 ZIP 包完成首次解析。"
                          action={
                            <Button size="small" type="primary" onClick={() => setActiveTab('sync')}>
                              去导入产物
                            </Button>
                          }
                        />
                      )}

                      <Card className="soft-card" bordered={false}>
                        <Space direction="vertical" size={14} style={{ width: '100%' }}>
                          <Row gutter={12} align="middle">
                            <Col flex="auto">
                              <Input
                                allowClear
                                size="large"
                                prefix={<SearchOutlined style={{ color: '#94a3b8' }} />}
                                placeholder="搜索模型名、中文业务描述、字段名或字段业务含义（例如：库存周转、SKU）..."
                                value={searchQuery}
                                onChange={(e) => setSearchQuery(e.target.value)}
                              />
                            </Col>
                            <Col>
                              <Select
                                allowClear
                                size="large"
                                style={{ width: 170 }}
                                placeholder="按数仓分层筛选"
                                value={selectedLayer}
                                onChange={setSelectedLayer}
                                options={(overview?.layers ?? []).map((l) => ({
                                  value: l.name,
                                  label: `${l.name} (${l.count})`,
                                }))}
                              />
                            </Col>
                            <Col>
                              <Select
                                allowClear
                                size="large"
                                style={{ width: 170 }}
                                placeholder="按业务主题筛选"
                                value={selectedDomain}
                                onChange={setSelectedDomain}
                                options={(overview?.domains ?? []).map((d) => ({
                                  value: d.name,
                                  label: `${d.name} (${d.count})`,
                                }))}
                              />
                            </Col>
                          </Row>

                          <Table
                            rowKey="unique_id"
                            loading={loadingModels}
                            dataSource={models}
                            pagination={{ pageSize: 12 }}
                            onRow={(record) => ({
                              onClick: () => openModelDetail(record.unique_id),
                              style: { cursor: 'pointer' },
                            })}
                            columns={[
                              {
                                title: '分层 / 优先级',
                                dataIndex: 'warehouse_layer',
                                width: 140,
                                render: (layer: string, rec: ModelSummary) => (
                                  <Space size={6}>
                                    <Tag color={LAYER_COLORS[layer] || 'default'} style={{ borderRadius: 999 }}>
                                      {layer}
                                    </Tag>
                                    <Text type="secondary" style={{ fontSize: 11 }}>
                                      P{rec.reuse_priority}
                                    </Text>
                                  </Space>
                                ),
                              },
                              {
                                title: 'Data Model / 中文业务描述',
                                dataIndex: 'name',
                                render: (_: string, rec: ModelSummary) => (
                                  <div>
                                    <div className="mono" style={{ fontWeight: 600, fontSize: 13.5 }}>
                                      {rec.name}
                                    </div>
                                    <div style={{ color: '#475569', fontSize: 13, marginTop: 2 }}>
                                      {rec.description || <Text type="secondary">（待补充中文描述）</Text>}
                                    </div>
                                  </div>
                                ),
                              },
                              {
                                title: '业务主题',
                                dataIndex: 'business_domain',
                                width: 120,
                                render: (v: string) => <Tag style={{ borderRadius: 999 }}>{v}</Tag>,
                              },
                              {
                                title: '字段数',
                                dataIndex: 'column_count',
                                width: 90,
                                align: 'right',
                              },
                              {
                                title: 'Superset 映射',
                                dataIndex: 'mapping_status',
                                width: 150,
                                render: (status: string, rec: ModelSummary) =>
                                  status === 'unmatched' ? (
                                    <Badge status="default" text="未绑定" />
                                  ) : (
                                    <Badge status="success" text={`Dataset #${rec.superset_dataset_id}`} />
                                  ),
                              },
                              {
                                title: '元数据来源',
                                dataIndex: 'source_origin',
                                width: 150,
                                render: (v: string) => <Text className="mono" type="secondary">{v}</Text>,
                              },
                            ]}
                          />
                        </Space>
                      </Card>
                    </Space>
                  ),
                },
                {
                  key: 'sync',
                  label: (
                    <span>
                      <CloudUploadOutlined /> 项目与文件导入
                    </span>
                  ),
                  children: (
                    <Space direction="vertical" size={20} style={{ width: '100%' }}>
                      <Card
                        className="soft-card"
                        bordered={false}
                        title={
                          <Space>
                            <FolderOpenOutlined style={{ color: '#4f46e5' }} />
                            服务器本地只读目录自动扫描（推荐同机部署）
                          </Space>
                        }
                        extra={
                          <Popconfirm
                            title="确认删除该项目？"
                            description="删除后将清空该项目的所有历史快照与映射记录，无法恢复。"
                            okText="确认删除"
                            okButtonProps={{ danger: true }}
                            cancelText="取消"
                            onConfirm={() => handleDeleteProject(selectedProject.id)}
                          >
                            <Button danger type="text" icon={<DeleteOutlined />}>
                              删除项目
                            </Button>
                          </Popconfirm>
                        }
                      >
                        <Space direction="vertical" size={12} style={{ width: '100%' }}>
                          <Text type="secondary">
                            自动发现目录下的 <Text className="mono">dbt_project.yml</Text>、
                            <Text className="mono">models/**/*.yml|sql</Text> 与{' '}
                            <Text className="mono">target/manifest.json, catalog.json, run_results.json</Text>
                            （路径须位于服务端环境变量 <Text className="mono">OCTOPUS_ALLOWED_LOCAL_ROOTS</Text> 白名单内）。
                          </Text>
                          <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                            <Input
                              className="mono"
                              style={{ flex: 1, minWidth: 320 }}
                              placeholder="例如：/srv/dbt/enterprise_dw"
                              value={localPathInput}
                              onChange={(e) => setLocalPathInput(e.target.value)}
                            />
                            <Button loading={savingPath} onClick={handleSaveLocalPath}>
                              保存路径
                            </Button>
                            <Button
                              type="primary"
                              icon={<SyncOutlined />}
                              loading={syncingLocal}
                              onClick={handleSyncLocal}
                            >
                              立即扫描同步
                            </Button>
                          </div>
                        </Space>
                      </Card>

                      <Card
                        className="soft-card"
                        bordered={false}
                        title={
                          <Space>
                            <BranchesOutlined style={{ color: '#4f46e5' }} />
                            Git 仓库只读拉取同步（支持私有仓库 PAT 加密存储）
                          </Space>
                        }
                      >
                        <Form form={gitForm} layout="vertical" initialValues={{ branch: 'main', subdir: '' }}>
                          <Row gutter={12}>
                            <Col xs={24} md={10}>
                              <Form.Item
                                name="repo_url"
                                label="Git 仓库地址（严禁在 URL 内嵌密码）"
                                rules={[{ required: true, message: '请输入 Git URL' }]}
                              >
                                <Input className="mono" placeholder="https://github.com/org/dbt-warehouse.git" />
                              </Form.Item>
                            </Col>
                            <Col xs={12} md={4}>
                              <Form.Item name="branch" label="分支">
                                <Input className="mono" placeholder="main" />
                              </Form.Item>
                            </Col>
                            <Col xs={12} md={5}>
                              <Form.Item name="subdir" label="子目录（可选）">
                                <Input className="mono" placeholder="如 warehouse_dbt" />
                              </Form.Item>
                            </Col>
                            <Col xs={24} md={5}>
                              <Form.Item name="token" label="只读 Token（可选）">
                                <Input.Password placeholder="仅加密落库或单次拉取" />
                              </Form.Item>
                            </Col>
                          </Row>
                          <Space>
                            <Button loading={syncingGit} onClick={() => handleGitSync(false)}>
                              单次只读拉取同步
                            </Button>
                            <Button
                              type="primary"
                              icon={<BranchesOutlined />}
                              loading={syncingGit}
                              onClick={() => handleGitSync(true)}
                            >
                              加密保存配置并同步
                            </Button>
                          </Space>
                        </Form>
                      </Card>

                      <Card
                        className="soft-card"
                        bordered={false}
                        title={`或手动导入 dbt 元数据产物 → ${selectedProject.name}`}
                      >
                        <Dragger
                          multiple
                          fileList={pendingFiles}
                          beforeUpload={() => false}
                          onChange={({ fileList }) => setPendingFiles(fileList)}
                          accept=".zip,.json,.yml,.yaml,.sql,.md"
                          style={{ borderRadius: 12, padding: '14px 12px' }}
                        >
                          <p className="ant-upload-drag-icon">
                            <InboxOutlined style={{ color: '#4f46e5' }} />
                          </p>
                          <p className="ant-upload-text">
                            拖拽或点击选择 dbt 产物文件（支持 ZIP 包或同时多选）
                          </p>
                          <p className="ant-upload-hint">
                            支持 manifest.json、catalog.json、run_results.json、schema.yml、dbt_project.yml 及模型 SQL
                          </p>
                        </Dragger>

                        <div style={{ marginTop: 16, display: 'flex', gap: 12, alignItems: 'center' }}>
                          <Input
                            style={{ maxWidth: 280 }}
                            placeholder="可选：关联 Git Commit Hash"
                            value={commitHash}
                            onChange={(e) => setCommitHash(e.target.value)}
                          />
                          <Button
                            type="primary"
                            icon={<CloudUploadOutlined />}
                            loading={uploading}
                            onClick={handleUpload}
                          >
                            开始解析并生成新快照
                          </Button>
                        </div>
                      </Card>

                      <Card className="soft-card" bordered={false} title="元数据同步快照历史 (Immutable Snapshots)">
                        <Table
                          rowKey="id"
                          dataSource={snapshots}
                          pagination={{ pageSize: 8 }}
                          columns={[
                            {
                              title: 'Snapshot',
                              dataIndex: 'id',
                              width: 120,
                              render: (id: number) => (
                                <Space>
                                  <Text className="mono">#{id}</Text>
                                  {selectedProject.active_snapshot_id === id && (
                                    <Tag color="processing">活跃</Tag>
                                  )}
                                </Space>
                              ),
                            },
                            {
                              title: '状态',
                              dataIndex: 'status',
                              width: 100,
                              render: (s: string) => (
                                <Tag color={s === 'ready' ? 'success' : 'error'}>{s}</Tag>
                              ),
                            },
                            {
                              title: '包含产物',
                              render: (_: unknown, r: SnapshotSummary) => (
                                <Space size={4}>
                                  {r.has_manifest && <Tag color="blue">manifest</Tag>}
                                  {r.has_catalog && <Tag color="cyan">catalog</Tag>}
                                  {r.has_run_results && <Tag color="green">run_results</Tag>}
                                </Space>
                              ),
                            },
                            {
                              title: '模型 / 字段 / 血缘边',
                              render: (_: unknown, r: SnapshotSummary) =>
                                `${r.stats_json.model_count ?? 0} / ${r.stats_json.column_count ?? 0} / ${r.stats_json.edge_count ?? 0}`,
                            },
                            {
                              title: '解析异常',
                              render: (_: unknown, r: SnapshotSummary) =>
                                r.parse_errors_json.length > 0 ? (
                                  <Tag color="warning">{r.parse_errors_json.length} 条错误</Tag>
                                ) : (
                                  <Text type="secondary">0</Text>
                                ),
                            },
                            { title: 'Commit', dataIndex: 'git_commit_hash', render: (v) => v || '-' },
                            {
                              title: '同步时间',
                              dataIndex: 'created_at',
                              render: (v: string) => new Date(v).toLocaleString(),
                            },
                          ]}
                        />
                      </Card>
                    </Space>
                  ),
                },
                {
                  key: 'mappings',
                  label: (
                    <span>
                      <LinkOutlined /> Superset 映射与回写
                    </span>
                  ),
                  children: (
                    <SupersetMappingPanel
                      project={selectedProject}
                      onRefreshCatalog={() => loadProjectData(selectedProject.id)}
                    />
                  ),
                },
                {
                  key: 'governance',
                  label: (
                    <span>
                      <SafetyCertificateOutlined /> 看板发布治理
                    </span>
                  ),
                  children: <GovernancePanel />,
                },
                {
                  key: 'mcp',
                  label: (
                    <span>
                      <RobotOutlined /> MCP 接入
                    </span>
                  ),
                  children: <McpAccessPanel />,
                },
                {
                  key: 'portal',
                  label: (
                    <span>
                      <AppstoreOutlined /> 业务 BI 门户预览
                    </span>
                  ),
                  children: <BusinessPortalPanel />,
                },
                {
                  key: 'audit',
                  label: (
                    <span>
                      <AuditOutlined /> 审计日志
                    </span>
                  ),
                  children: <AuditLogPanel />,
                },
                {
                  key: 'rules',
                  label: (
                    <span>
                      <SettingOutlined /> 分层规则与复用权重
                    </span>
                  ),
                  children: (
                    <Space direction="vertical" size={20} style={{ width: '100%' }}>
                      <Card className="soft-card" bordered={false} title="当前项目 Warehouse Layer 规则链">
                        <Table
                          rowKey={(r) => `${r.id ?? r.name}-${r.match_pattern}`}
                          dataSource={layerRules}
                          pagination={false}
                          columns={[
                            { title: '规则序', dataIndex: 'rule_order', width: 80 },
                            {
                              title: '分层名',
                              dataIndex: 'name',
                              width: 110,
                              render: (v: string) => <Tag color={LAYER_COLORS[v] || 'default'}>{v}</Tag>,
                            },
                            { title: '匹配方式', dataIndex: 'match_type', width: 140 },
                            {
                              title: '匹配表达式',
                              dataIndex: 'match_pattern',
                              render: (v: string) => <Text className="mono">{v}</Text>,
                            },
                            {
                              title: 'AI 复用权重',
                              dataIndex: 'reuse_priority',
                              width: 120,
                              render: (v: number) => <Tag color="geekblue">P{v}</Tag>,
                            },
                            { title: '说明', dataIndex: 'description' },
                          ]}
                        />
                      </Card>

                      <Card className="soft-card" bordered={false} title="追加自定义分层规则">
                        <Form form={ruleForm} layout="inline" onFinish={handleAddLayerRule}>
                          <Form.Item name="name" rules={[{ required: true, message: '分层名' }]}>
                            <Input placeholder="分层名 (如 MART)" style={{ width: 140 }} />
                          </Form.Item>
                          <Form.Item name="match_type" initialValue="name_regex">
                            <Select
                              style={{ width: 150 }}
                              options={[
                                { value: 'manual_override', label: '人工覆盖' },
                                { value: 'meta_key', label: 'meta 键值' },
                                { value: 'tag', label: 'dbt tag' },
                                { value: 'path_regex', label: '路径正则' },
                                { value: 'name_regex', label: '名称正则' },
                              ]}
                            />
                          </Form.Item>
                          <Form.Item name="match_pattern" rules={[{ required: true, message: '表达式' }]}>
                            <Input placeholder="如 ^mart_ 或 layer=mart" style={{ width: 200 }} />
                          </Form.Item>
                          <Form.Item name="reuse_priority" initialValue={90}>
                            <InputNumber min={0} max={1000} placeholder="权重" />
                          </Form.Item>
                          <Form.Item name="rule_order" initialValue={50}>
                            <InputNumber min={1} max={999} placeholder="顺序" />
                          </Form.Item>
                          <Form.Item name="description" initialValue="">
                            <Input placeholder="分层说明" style={{ width: 200 }} />
                          </Form.Item>
                          <Form.Item>
                            <Button type="primary" htmlType="submit">
                              追加规则
                            </Button>
                          </Form.Item>
                        </Form>
                      </Card>
                    </Space>
                  ),
                },
              ]}
            />
          )}
        </Content>
      </Layout>

      <Drawer
        title={
          modelDetail ? (
            <Space>
              <Tag color={LAYER_COLORS[modelDetail.warehouse_layer] || 'default'}>
                {modelDetail.warehouse_layer}
              </Tag>
              <span className="mono">{modelDetail.name}</span>
            </Space>
          ) : (
            '模型详情'
          )
        }
        width={920}
        open={detailOpen}
        onClose={() => setDetailOpen(false)}
        loading={loadingDetail}
      >
        {modelDetail && (
          <Space direction="vertical" size={20} style={{ width: '100%' }}>
            <Descriptions bordered size="small" column={2}>
              <Descriptions.Item label="业务描述" span={2}>
                {modelDetail.description || '—'}
              </Descriptions.Item>
              <Descriptions.Item label="物理目标 (FQN)">
                <Text className="mono">{modelDetail.relation_fqn || '—'}</Text>
              </Descriptions.Item>
              <Descriptions.Item label="物化方式">{modelDetail.materialized}</Descriptions.Item>
              <Descriptions.Item label="业务主题">{modelDetail.business_domain}</Descriptions.Item>
              <Descriptions.Item label="最近运行状态">
                {modelDetail.last_run_status ? (
                  <Tag color={modelDetail.last_run_status === 'success' ? 'success' : 'error'}>
                    {modelDetail.last_run_status}
                  </Tag>
                ) : (
                  '—'
                )}
              </Descriptions.Item>
            </Descriptions>

            <Card size="small" title="字段业务文档与真实结构" style={{ borderRadius: 12 }}>
              <Table
                rowKey="name"
                size="small"
                pagination={false}
                dataSource={modelDetail.columns}
                columns={[
                  {
                    title: '字段名',
                    dataIndex: 'name',
                    render: (v: string, c) => (
                      <Space size={4}>
                        <Text className="mono" strong>
                          {v}
                        </Text>
                        {c.is_pk_like && <Tag color="gold">PK</Tag>}
                        {!c.is_nullable && <Tag color="red">NOT NULL</Tag>}
                      </Space>
                    ),
                  },
                  {
                    title: '物理类型',
                    dataIndex: 'data_type',
                    render: (v: string) => <Text className="mono">{v || '—'}</Text>,
                  },
                  {
                    title: '中文业务含义',
                    dataIndex: 'description',
                    render: (v: string) => v || <Text type="secondary">待补充</Text>,
                  },
                  {
                    title: '测试规则',
                    dataIndex: 'tests_json',
                    render: (tests: string[]) =>
                      tests.length ? tests.map((t) => <Tag key={t}>{t}</Tag>) : '—',
                  },
                  {
                    title: '来源',
                    dataIndex: 'source_origin',
                    render: (v: string) => <Text className="mono" type="secondary">{v}</Text>,
                  },
                ]}
              />
            </Card>

            <Card size="small" title="上下游数仓血缘" style={{ borderRadius: 12 }}>
              <LineageView lineage={lineage} onSelectModel={openModelDetail} />
            </Card>

            <Card
              size="small"
              title={
                <Space>
                  <LinkOutlined /> Superset Physical Dataset 1:1 映射绑定
                </Space>
              }
              style={{ borderRadius: 12 }}
            >
              <Form form={bindForm} layout="inline" onFinish={handleBindMapping}>
                <Form.Item
                  name="superset_dataset_id"
                  label="Dataset ID"
                  rules={[{ required: true, message: '请输入 Superset Dataset ID' }]}
                >
                  <InputNumber min={1} placeholder="如 42" />
                </Form.Item>
                <Form.Item
                  name="superset_table_name"
                  label="物理表名"
                  rules={[{ required: true, message: '请输入表名' }]}
                >
                  <Input style={{ width: 320 }} className="mono" />
                </Form.Item>
                <Form.Item>
                  <Button type="primary" htmlType="submit">
                    保存绑定
                  </Button>
                </Form.Item>
              </Form>
            </Card>
          </Space>
        )}
      </Drawer>

      <Modal
        title="使用 Superset 账号登录（自动识别角色权限）"
        open={loginModalOpen}
        onOk={handleLogin}
        onCancel={() => setLoginModalOpen(false)}
        confirmLoading={loggingIn}
        okText="登录"
        cancelText="取消"
      >
        <Form
          form={loginForm}
          layout="vertical"
          initialValues={{ superset_url: getSavedSupersetUrl() }}
        >
          <Form.Item name="superset_url" label="Superset 地址">
            <Input className="mono" placeholder="http://localhost:8088" />
          </Form.Item>
          <Form.Item
            name="username"
            label="Superset 用户名"
            rules={[{ required: true, message: '请输入用户名' }]}
          >
            <Input placeholder="admin / bi_admin / viewer_demo" />
          </Form.Item>
          <Form.Item
            name="password"
            label="密码"
            rules={[{ required: true, message: '请输入密码' }]}
          >
            <Input.Password />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title="新建 dbt 数仓项目"
        open={createModalOpen}
        onOk={handleCreateProject}
        onCancel={() => setCreateModalOpen(false)}
        okText="创建"
        cancelText="取消"
      >
        <Form
          form={createForm}
          layout="vertical"
          initialValues={{ adapter_type: 'mysql', connector_type: 'local_ro' }}
        >
          <Form.Item
            name="name"
            label="项目名称"
            rules={[{ required: true, message: '请输入项目名称' }]}
          >
            <Input placeholder="例如：enterprise-mysql-dw" />
          </Form.Item>
          <Form.Item name="description" label="项目描述" initialValue="">
            <Input.TextArea rows={2} placeholder="简要说明数仓业务范围" />
          </Form.Item>
          <Form.Item name="adapter_type" label="数仓方言">
            <Select
              options={[
                { value: 'mysql', label: 'MySQL (dbt-mysql)' },
                { value: 'postgres', label: 'PostgreSQL' },
              ]}
            />
          </Form.Item>
          <Form.Item name="connector_type" label="默认接入方式">
            <Select
              options={[
                { value: 'local_ro', label: '服务器本地只读目录（自动发现）' },
                { value: 'upload', label: 'Web 文件 / ZIP 手动导入' },
              ]}
            />
          </Form.Item>
          <Form.Item name="local_path" label="服务器 dbt 项目路径（本地只读目录模式可选填）">
            <Input className="mono" placeholder="例如：/srv/dbt/enterprise_dw" />
          </Form.Item>
          <Form.Item name="superset_database_id" label="关联 Superset Database ID（可选）">
            <InputNumber min={1} style={{ width: '100%' }} placeholder="Phase 2 联调 Superset 后可填入" />
          </Form.Item>
        </Form>
      </Modal>
    </ConfigProvider>
  );
}

export default App;

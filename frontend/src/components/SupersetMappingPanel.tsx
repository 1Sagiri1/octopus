import { useCallback, useEffect, useState } from 'react';
import {
  Alert,
  Badge,
  Button,
  Card,
  Input,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from 'antd';
import {
  ApiOutlined,
  CheckCircleOutlined,
  CloudSyncOutlined,
  LinkOutlined,
  PlusOutlined,
} from '@ant-design/icons';
import { getSavedAuthToken, getSavedSupersetUrl } from '../api/auth';
import { dbtApi, type DatasetMapping, type DbtProject } from '../api/dbt';
import {
  supersetApi,
  type AutoMatchResult,
  type SupersetDatabase,
  type WritebackResult,
} from '../api/phase2';

const { Text } = Typography;

interface Props {
  project: DbtProject;
  onRefreshCatalog: () => void;
}

export function SupersetMappingPanel({ project, onRefreshCatalog }: Props) {
  const [msgApi, contextHolder] = message.useMessage();
  const [supersetUrl, setSupersetUrl] = useState(getSavedSupersetUrl());
  const [supersetToken, setSupersetToken] = useState(getSavedAuthToken());

  const [databases, setDatabases] = useState<SupersetDatabase[]>([]);
  const [mappings, setMappings] = useState<DatasetMapping[]>([]);
  const [matchResult, setMatchResult] = useState<AutoMatchResult | null>(null);
  const [writebackResult, setWritebackResult] = useState<WritebackResult | null>(null);
  const [schemaDrift, setSchemaDrift] = useState<{
    checked_models: number;
    drifted_models: number;
    items: Array<{
      model_unique_id: string;
      model_name: string;
      superset_dataset_id: number;
      is_drifted: boolean;
      missing_in_db: string[];
      undocumented_in_dbt: string[];
    }>;
  } | null>(null);
  const [loading, setLoading] = useState(false);

  const loadMappings = useCallback(async () => {
    try {
      const list = await supersetApi.listMappings(project.id);
      setMappings(list);
    } catch (err) {
      msgApi.error(`加载映射列表失败: ${(err as Error).message}`);
    }
  }, [msgApi, project.id]);

  useEffect(() => {
    loadMappings();
  }, [loadMappings]);

  const requireToken = () => {
    if (!supersetToken.trim()) {
      msgApi.warning('请先填入您个人的 Superset JWT 或 API Key（仅本次请求透传，不在服务端落盘）');
      return false;
    }
    return true;
  };

  const handleTestSuperset = async () => {
    if (!requireToken()) return;
    setLoading(true);
    try {
      const dbs = await supersetApi.listDatabases(supersetToken, supersetUrl);
      setDatabases(dbs);
      msgApi.success(`Superset 连接成功，发现 ${dbs.length} 个数据源`);
    } catch (err) {
      msgApi.error((err as Error).message);
    } finally {
      setLoading(false);
    }
  };

  const handleAutoMatch = async () => {
    if (!requireToken()) return;
    setLoading(true);
    try {
      const res = await supersetApi.autoMatch(project.id, supersetToken, supersetUrl);
      setMatchResult(res);
      msgApi.success(
        `自动匹配完成：匹配 ${res.auto_matched} 个、保留人工 ${res.preserved_manual} 个、歧义 ${res.ambiguous} 个、未匹配 ${res.unmatched} 个`,
      );
      await loadMappings();
      onRefreshCatalog();
    } catch (err) {
      msgApi.error((err as Error).message);
    } finally {
      setLoading(false);
    }
  };

  const handleCreateDataset = async (modelUniqueId: string) => {
    if (!requireToken()) return;
    setLoading(true);
    try {
      const created = await supersetApi.createPhysicalDataset(
        project.id,
        modelUniqueId,
        supersetToken,
        supersetUrl,
        project.superset_database_id ?? databases[0]?.id,
      );
      msgApi.success(`已在 Superset 创建并绑定 Physical Dataset #${created.superset_dataset_id}`);
      await loadMappings();
      onRefreshCatalog();
    } catch (err) {
      msgApi.error((err as Error).message);
    } finally {
      setLoading(false);
    }
  };

  const handleConfirmCandidate = async (
    modelUniqueId: string,
    datasetId: number,
    tableName: string,
  ) => {
    try {
      await dbtApi.bindMapping(project.id, modelUniqueId, {
        superset_dataset_id: datasetId,
        superset_table_name: tableName,
      });
      msgApi.success(`已确认绑定 Dataset #${datasetId}`);
      await loadMappings();
      onRefreshCatalog();
    } catch (err) {
      msgApi.error((err as Error).message);
    }
  };

  const handleCheckSchemaDrift = async () => {
    if (!requireToken()) return;
    setLoading(true);
    try {
      const res = await supersetApi.checkSchemaDrift(project.id, supersetToken, supersetUrl);
      setSchemaDrift(res);
      if (res.drifted_models > 0) {
        msgApi.warning(`检测 ${res.checked_models} 个模型，发现 ${res.drifted_models} 个存在库表与 dbt 结构差异`);
      } else {
        msgApi.success(`检测 ${res.checked_models} 个已绑定模型，实时 MySQL 结构与 dbt 快照一致`);
      }
    } catch (err) {
      msgApi.error((err as Error).message);
    } finally {
      setLoading(false);
    }
  };

  const handleWriteback = async (dryRun: boolean) => {
    if (!requireToken()) return;
    setLoading(true);
    try {
      const res = await supersetApi.writeback(project.id, supersetToken, {
        dryRun,
        supersetUrl,
      });
      setWritebackResult(res);
      msgApi.success(
        dryRun
          ? `预览完成：涉及 ${res.results.length} 个已绑定模型`
          : `中文描述回写完成：处理 ${res.results.length} 个已绑定模型`,
      );
      await loadMappings();
    } catch (err) {
      msgApi.error((err as Error).message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <Space direction="vertical" size={20} style={{ width: '100%' }}>
      {contextHolder}
      <Card
        className="soft-card"
        bordered={false}
        title={
          <Space>
            <ApiOutlined style={{ color: '#4f46e5' }} />
            Superset Per-User 身份透传连接（零共享超级账号）
          </Space>
        }
      >
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <Text type="secondary">
            所有自动匹配、一键建 Dataset 与受控中文回写操作均使用您本人 Superset Token 透传执行，严格继承
            Superset RBAC 与 RLS；Token 仅保留在当前浏览器内存中。
          </Text>
          <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
            <Input
              className="mono"
              style={{ width: 280 }}
              placeholder="Superset URL (如 http://localhost:8088)"
              value={supersetUrl}
              onChange={(e) => setSupersetUrl(e.target.value)}
            />
            <Input.Password
              className="mono"
              style={{ flex: 1, minWidth: 280 }}
              placeholder="粘贴本人 Superset Access Token / API Key"
              value={supersetToken}
              onChange={(e) => setSupersetToken(e.target.value)}
            />
            <Button loading={loading} onClick={handleTestSuperset}>
              测试连接
            </Button>
            <Button
              type="primary"
              icon={<LinkOutlined />}
              loading={loading}
              onClick={handleAutoMatch}
            >
              自动匹配 Physical Dataset
            </Button>
          </div>
          {databases.length > 0 && (
            <Space wrap size={6}>
              <Text type="secondary">可用 Superset 数据源：</Text>
              {databases.map((db) => (
                <Tag key={db.id} color="blue" style={{ borderRadius: 999 }}>
                  #{db.id} {db.database_name} ({db.backend})
                </Tag>
              ))}
            </Space>
          )}
        </Space>
      </Card>

      {matchResult && matchResult.ambiguous_items.length > 0 && (
        <Alert
          type="warning"
          showIcon
          message={`发现 ${matchResult.ambiguous_items.length} 个存在映射歧义的模型（已阻止自动绑定，请人工确认）`}
          description={
            <Space direction="vertical" style={{ width: '100%', marginTop: 8 }}>
              {matchResult.ambiguous_items.map((item) => (
                <div key={item.model_unique_id}>
                  <Text className="mono" strong>
                    {item.model_name}
                  </Text>{' '}
                  ({item.relation_fqn})：
                  <Space wrap style={{ marginLeft: 8 }}>
                    {item.candidates.map((cand) => (
                      <Button
                        key={cand.superset_dataset_id}
                        size="small"
                        onClick={() =>
                          handleConfirmCandidate(
                            item.model_unique_id,
                            cand.superset_dataset_id,
                            cand.schema ? `${cand.schema}.${cand.table_name}` : cand.table_name,
                          )
                        }
                      >
                        绑定 Dataset #{cand.superset_dataset_id} ({cand.schema}.{cand.table_name})
                      </Button>
                    ))}
                  </Space>
                </div>
              ))}
            </Space>
          }
        />
      )}

      <Card
        className="soft-card"
        bordered={false}
        title="dbt Data Model ↔ Superset Physical Dataset 映射列表"
        extra={
          <Space>
            <Button loading={loading} onClick={handleCheckSchemaDrift}>
              实时库表 vs dbt 差异检查
            </Button>
            <Button loading={loading} onClick={() => handleWriteback(true)}>
              预览中文回写 (Dry-Run)
            </Button>
            <Button
              type="primary"
              icon={<CloudSyncOutlined />}
              loading={loading}
              onClick={() => handleWriteback(false)}
            >
              回写中文描述到 Superset
            </Button>
          </Space>
        }
      >
        <Table
          rowKey="id"
          dataSource={mappings}
          pagination={{ pageSize: 12 }}
          columns={[
            {
              title: 'dbt Data Model',
              dataIndex: 'model_unique_id',
              render: (uid: string) => <Text className="mono">{uid}</Text>,
            },
            {
              title: '映射状态',
              dataIndex: 'status',
              width: 140,
              render: (s: string) => {
                if (s === 'auto_matched') return <Badge status="success" text="自动匹配" />;
                if (s === 'manual_bound') return <Badge status="processing" text="人工绑定" />;
                if (s === 'ambiguous') return <Badge status="warning" text="存在歧义" />;
                return <Badge status="default" text="未匹配" />;
              },
            },
            {
              title: 'Superset Physical Dataset',
              render: (_: unknown, r: DatasetMapping) =>
                r.superset_dataset_id ? (
                  <Space>
                    <Tag color="geekblue">#{r.superset_dataset_id}</Tag>
                    <Text className="mono">{r.superset_table_name}</Text>
                  </Space>
                ) : (
                  <Text type="secondary">—</Text>
                ),
            },
            {
              title: '防覆盖锁定列',
              dataIndex: 'locked_columns_json',
              render: (cols: string[]) =>
                cols.length ? cols.map((c) => <Tag key={c}>{c}</Tag>) : <Text type="secondary">无</Text>,
            },
            {
              title: '操作',
              width: 180,
              render: (_: unknown, r: DatasetMapping) =>
                r.superset_dataset_id ? (
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    <CheckCircleOutlined style={{ color: '#16a34a', marginRight: 4 }} />
                    可回写中文描述
                  </Text>
                ) : (
                  <Button
                    size="small"
                    icon={<PlusOutlined />}
                    loading={loading}
                    onClick={() => handleCreateDataset(r.model_unique_id)}
                  >
                    在 Superset 建表
                  </Button>
                ),
            },
          ]}
        />
      </Card>

      {schemaDrift && (
        <Card className="soft-card" bordered={false} title="实时库表结构 vs dbt 活跃快照差异报告">
          <Table
            rowKey="model_unique_id"
            size="small"
            pagination={false}
            dataSource={schemaDrift.items}
            columns={[
              { title: '模型', dataIndex: 'model_name', render: (v) => <Text className="mono">{v}</Text> },
              { title: 'Dataset ID', dataIndex: 'superset_dataset_id', width: 100 },
              {
                title: '状态',
                dataIndex: 'is_drifted',
                width: 100,
                render: (v: boolean) => (v ? <Tag color="warning">有差异</Tag> : <Tag color="success">一致</Tag>),
              },
              {
                title: 'dbt 有但库表缺失列',
                dataIndex: 'missing_in_db',
                render: (cols: string[]) => (cols.length ? cols.map((c) => <Tag color="error" key={c}>{c}</Tag>) : '—'),
              },
              {
                title: '库表新增但 dbt 未写文档列',
                dataIndex: 'undocumented_in_dbt',
                render: (cols: string[]) => (cols.length ? cols.map((c) => <Tag color="orange" key={c}>{c}</Tag>) : '—'),
              },
            ]}
          />
        </Card>
      )}

      {writebackResult && (
        <Card
          className="soft-card"
          bordered={false}
          title={writebackResult.dry_run ? '中文回写预览结果 (Dry-Run)' : '中文回写执行报告'}
        >
          <Table
            rowKey="model_unique_id"
            size="small"
            pagination={false}
            dataSource={writebackResult.results}
            columns={[
              { title: '模型', dataIndex: 'model_name', render: (v) => <Text className="mono">{v}</Text> },
              { title: 'Dataset ID', dataIndex: 'dataset_id', width: 100 },
              {
                title: '模型描述更新',
                dataIndex: 'model_description_updated',
                width: 120,
                render: (v: boolean) => (v ? <Tag color="success">是</Tag> : <Tag>无变化</Tag>),
              },
              {
                title: '更新字段',
                dataIndex: 'updated_columns',
                render: (cols: string[]) =>
                  cols.length ? cols.map((c) => <Tag color="blue" key={c}>{c}</Tag>) : '—',
              },
              {
                title: '跳过锁定列',
                dataIndex: 'skipped_locked_columns',
                render: (cols: string[]) =>
                  cols.length ? cols.map((c) => <Tag color="orange" key={c}>{c}</Tag>) : '—',
              },
            ]}
          />
        </Card>
      )}
    </Space>
  );
}

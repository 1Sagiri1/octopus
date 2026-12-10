import { useCallback, useEffect, useState } from 'react';
import {
  Alert,
  Button,
  Card,
  Form,
  Input,
  Popconfirm,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from 'antd';
import { CopyOutlined, KeyOutlined, RobotOutlined, StopOutlined } from '@ant-design/icons';
import { mcpApi, type McpClientConfigTemplate, type McpToken, type McpTokenCreated } from '../api/phase2';

const { Text, Paragraph } = Typography;

export function McpAccessPanel() {
  const [msgApi, contextHolder] = message.useMessage();
  const [form] = Form.useForm();
  const [tokens, setTokens] = useState<McpToken[]>([]);
  const [template, setTemplate] = useState<McpClientConfigTemplate | null>(null);
  const [newlyCreated, setNewlyCreated] = useState<McpTokenCreated | null>(null);
  const [creating, setCreating] = useState(false);

  const loadAll = useCallback(async () => {
    try {
      const [list, cfg] = await Promise.all([mcpApi.listTokens(), mcpApi.getClientConfig()]);
      setTokens(list);
      setTemplate(cfg);
    } catch (err) {
      msgApi.error(`加载 MCP 配置失败: ${(err as Error).message}`);
    }
  }, [msgApi]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const handleCreate = async () => {
    try {
      const vals = await form.validateFields();
      setCreating(true);
      const created = await mcpApi.createToken(vals);
      setNewlyCreated(created);
      form.resetFields();
      msgApi.success('已生成个人 Octopus MCP Token（仅展示一次，请立即复制）');
      await loadAll();
    } catch (err) {
      if ((err as Error).message) msgApi.error((err as Error).message);
    } finally {
      setCreating(false);
    }
  };

  const handleRevoke = async (tokenId: number) => {
    try {
      await mcpApi.revokeToken(tokenId);
      msgApi.success('Token 已吊销，立即失效');
      await loadAll();
    } catch (err) {
      msgApi.error((err as Error).message);
    }
  };

  const copyJson = async (obj: unknown) => {
    try {
      await navigator.clipboard.writeText(JSON.stringify(obj, null, 2));
      msgApi.success('已复制双 MCP 客户端配置 JSON');
    } catch {
      msgApi.warning('浏览器不支持自动复制，请手动全选代码块复制');
    }
  };

  const snippetObj = newlyCreated?.client_config_snippet ?? template?.client_config_snippet ?? {};

  return (
    <Space direction="vertical" size={20} style={{ width: '100%' }}>
      {contextHolder}
      <Card
        className="soft-card"
        bordered={false}
        title={
          <Space>
            <RobotOutlined style={{ color: '#4f46e5' }} />
            双 MCP 远程接入配置（Streamable HTTP · 零本地安装）
          </Space>
        }
        extra={
          <Button icon={<CopyOutlined />} onClick={() => copyJson(snippetObj)}>
            一键复制配置 JSON
          </Button>
        }
      >
        <Paragraph type="secondary" style={{ marginBottom: 12 }}>
          在 Cursor / Claude Desktop / 企业通用 Agent 中同时挂载以下两个远程 MCP 端点：
          <Text className="mono"> octopus-dbt</Text> 提供 MySQL 数仓分层、字段中文语义、血缘与 Dataset 映射；
          <Text className="mono"> superset</Text> 直接以您的个人 RBAC/RLS 权限预览并创建图表与 Dashboard。
        </Paragraph>
        <pre
          className="mono"
          style={{
            background: '#0f172a',
            color: '#e2e8f0',
            padding: 16,
            borderRadius: 12,
            overflowX: 'auto',
            fontSize: 12.5,
            margin: 0,
          }}
        >
          {JSON.stringify(snippetObj, null, 2)}
        </pre>
      </Card>

      {newlyCreated && (
        <Alert
          type="success"
          showIcon
          closable
          onClose={() => setNewlyCreated(null)}
          message="个人 Octopus MCP Token 已生成（请妥善保存，关闭后不再展示明文）"
          description={
            <Space direction="vertical" style={{ marginTop: 6 }}>
              <Text className="mono" copyable strong>
                {newlyCreated.token}
              </Text>
              <Text type="secondary">上方配置 JSON 已自动填入此 Token，可直接一键复制使用。</Text>
            </Space>
          }
        />
      )}

      <Card
        className="soft-card"
        bordered={false}
        title={
          <Space>
            <KeyOutlined style={{ color: '#4f46e5' }} />
            个人 MCP Token 管理（绑定 Superset 用户名落入审计日志）
          </Space>
        }
      >
        <Form form={form} layout="inline" onFinish={handleCreate} style={{ marginBottom: 18 }}>
          <Form.Item
            name="superset_username"
            rules={[{ required: true, message: '请输入 Superset 用户名' }]}
          >
            <Input placeholder="Superset 用户名 (如 alice_bi)" style={{ width: 220 }} />
          </Form.Item>
          <Form.Item name="name" rules={[{ required: true, message: '请输入设备/用途备注' }]}>
            <Input placeholder="备注 (如 cursor-macbook)" style={{ width: 220 }} />
          </Form.Item>
          <Form.Item>
            <Button type="primary" htmlType="submit" loading={creating}>
              生成新 Token
            </Button>
          </Form.Item>
        </Form>

        <Table
          rowKey="id"
          dataSource={tokens}
          pagination={false}
          columns={[
            { title: '备注', dataIndex: 'name' },
            {
              title: '绑定 Superset 用户',
              dataIndex: 'superset_username',
              render: (v: string) => <Text className="mono">{v}</Text>,
            },
            {
              title: '前缀',
              dataIndex: 'token_prefix',
              render: (v: string) => <Text className="mono">{v}...</Text>,
            },
            {
              title: '状态',
              dataIndex: 'is_active',
              width: 100,
              render: (active: boolean) =>
                active ? <Tag color="success">有效</Tag> : <Tag color="default">已吊销</Tag>,
            },
            {
              title: '最近调用',
              dataIndex: 'last_used_at',
              render: (v: string | null) => (v ? new Date(v).toLocaleString() : '尚未使用'),
            },
            {
              title: '操作',
              width: 110,
              render: (_: unknown, r: McpToken) =>
                r.is_active ? (
                  <Popconfirm
                    title="确认吊销该 Token？"
                    description="吊销后绑定该 Token 的 MCP 客户端将立即失去访问权限。"
                    okText="确认吊销"
                    okButtonProps={{ danger: true }}
                    cancelText="取消"
                    onConfirm={() => handleRevoke(r.id)}
                  >
                    <Button danger size="small" icon={<StopOutlined />}>
                      吊销
                    </Button>
                  </Popconfirm>
                ) : (
                  '—'
                ),
            },
          ]}
        />
      </Card>
    </Space>
  );
}

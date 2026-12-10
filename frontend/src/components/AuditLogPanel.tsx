import { useCallback, useEffect, useState } from 'react';
import { Button, Card, Input, Space, Table, Tag, Typography, message } from 'antd';
import { AuditOutlined, ReloadOutlined } from '@ant-design/icons';
import { governanceApi, type AuditLogItem } from '../api/phase3';

const { Text } = Typography;

export function AuditLogPanel() {
  const [msgApi, contextHolder] = message.useMessage();
  const [logs, setLogs] = useState<AuditLogItem[]>([]);
  const [actorFilter, setActorFilter] = useState('');
  const [actionFilter, setActionFilter] = useState('');
  const [loading, setLoading] = useState(false);

  const loadLogs = useCallback(async () => {
    setLoading(true);
    try {
      const list = await governanceApi.listAuditLogs({
        actor: actorFilter.trim() || undefined,
        action: actionFilter.trim() || undefined,
        limit: 100,
      });
      setLogs(list);
    } catch (err) {
      msgApi.error(`加载审计日志失败: ${(err as Error).message}`);
    } finally {
      setLoading(false);
    }
  }, [actionFilter, actorFilter, msgApi]);

  useEffect(() => {
    loadLogs();
  }, [loadLogs]);

  return (
    <Card
      className="soft-card"
      bordered={false}
      title={
        <Space>
          <AuditOutlined style={{ color: '#4f46e5' }} />
          平台操作与 MCP 调用审计日志
        </Space>
      }
      extra={
        <Button icon={<ReloadOutlined />} loading={loading} onClick={loadLogs}>
          刷新
        </Button>
      }
    >
      {contextHolder}
      <Space direction="vertical" size={14} style={{ width: '100%' }}>
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          <Input
            allowClear
            style={{ width: 220 }}
            placeholder="按操作人筛选 (如 alice_bi)"
            value={actorFilter}
            onChange={(e) => setActorFilter(e.target.value)}
          />
          <Input
            allowClear
            style={{ width: 260 }}
            placeholder="按动作关键字筛选 (如 mcp_tool / publish)"
            value={actionFilter}
            onChange={(e) => setActionFilter(e.target.value)}
          />
          <Button type="primary" onClick={loadLogs}>
            查询
          </Button>
        </div>

        <Table
          rowKey="id"
          loading={loading}
          dataSource={logs}
          pagination={{ pageSize: 15 }}
          columns={[
            {
              title: '时间',
              dataIndex: 'created_at',
              width: 180,
              render: (v: string) => new Date(v).toLocaleString(),
            },
            {
              title: '操作人',
              dataIndex: 'actor',
              width: 130,
              render: (v: string) => <Text className="mono">{v}</Text>,
            },
            {
              title: '动作',
              dataIndex: 'action',
              width: 220,
              render: (v: string) => (
                <Tag color={v.startsWith('mcp_tool:') ? 'purple' : v.includes('drift') ? 'error' : 'blue'}>
                  {v}
                </Tag>
              ),
            },
            {
              title: '对象',
              width: 200,
              render: (_: unknown, r: AuditLogItem) => (
                <Text className="mono">
                  {r.target_type}:{r.target_id}
                </Text>
              ),
            },
            {
              title: '详情',
              dataIndex: 'detail_json',
              render: (d: Record<string, unknown>) => (
                <Text className="mono" type="secondary" style={{ fontSize: 12 }}>
                  {JSON.stringify(d)}
                </Text>
              ),
            },
          ]}
        />
      </Space>
    </Card>
  );
}

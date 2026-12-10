import { useCallback, useEffect, useState } from 'react';
import {
  Button,
  Card,
  Col,
  Empty,
  Input,
  Row,
  Segmented,
  Space,
  Tag,
  Typography,
  message,
} from 'antd';
import {
  ExportOutlined,
  SearchOutlined,
  StarFilled,
  StarOutlined,
} from '@ant-design/icons';
import { portalApi, type PortalDashboardItem } from '../api/auth';

const { Title, Text } = Typography;

export function BusinessPortalPanel() {
  const [msgApi, contextHolder] = message.useMessage();
  const [dashboards, setDashboards] = useState<PortalDashboardItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [search, setSearch] = useState('');
  const [viewMode, setViewMode] = useState<'all' | 'favorites'>('all');

  const loadDashboards = useCallback(async () => {
    setLoading(true);
    try {
      const res = await portalApi.listDashboards({
        q: search.trim() || undefined,
        favorites_only: viewMode === 'favorites',
      });
      setDashboards(res.dashboards);
    } catch (err) {
      msgApi.error(`加载已授权看板失败: ${(err as Error).message}`);
    } finally {
      setLoading(false);
    }
  }, [msgApi, search, viewMode]);

  useEffect(() => {
    loadDashboards();
  }, [loadDashboards]);

  const toggleFavorite = async (item: PortalDashboardItem) => {
    try {
      if (item.is_favorite) {
        await portalApi.removeFavorite(item.superset_dashboard_id);
      } else {
        await portalApi.addFavorite(item.superset_dashboard_id);
      }
      await loadDashboards();
    } catch (err) {
      msgApi.error((err as Error).message);
    }
  };

  return (
    <Space direction="vertical" size={20} style={{ width: '100%' }}>
      {contextHolder}
      <Card className="soft-card" bordered={false}>
        <Row gutter={12} align="middle" justify="space-between">
          <Col flex="auto">
            <Input
              allowClear
              size="large"
              prefix={<SearchOutlined style={{ color: '#94a3b8' }} />}
              placeholder="搜索已授权的 BI 看板或业务主题..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </Col>
          <Col>
            <Segmented
              size="large"
              value={viewMode}
              onChange={(v) => setViewMode(v as 'all' | 'favorites')}
              options={[
                { value: 'all', label: '全部授权看板' },
                { value: 'favorites', label: '我的收藏' },
              ]}
            />
          </Col>
        </Row>
      </Card>

      {dashboards.length === 0 && !loading ? (
        <Card className="soft-card" bordered={false} style={{ padding: '40px 0' }}>
          <Empty description="暂无符合条件的已发布授权看板（请联系 BI 管理员授权角色）" />
        </Card>
      ) : (
        <Row gutter={[18, 18]}>
          {dashboards.map((item) => (
            <Col xs={24} md={12} lg={8} key={item.superset_dashboard_id}>
              <Card
                className="soft-card"
                bordered={false}
                hoverable
                loading={loading}
                style={{ height: '100%' }}
                actions={[
                  <Button
                    key="fav"
                    type="text"
                    icon={
                      item.is_favorite ? (
                        <StarFilled style={{ color: '#eab308' }} />
                      ) : (
                        <StarOutlined />
                      )
                    }
                    onClick={() => toggleFavorite(item)}
                  >
                    {item.is_favorite ? '已收藏' : '收藏'}
                  </Button>,
                  <Button
                    key="open"
                    type="link"
                    icon={<ExportOutlined />}
                    href={item.view_url}
                    target="_blank"
                    rel="noreferrer"
                  >
                    打开看板
                  </Button>,
                ]}
              >
                <Space direction="vertical" size={8} style={{ width: '100%' }}>
                  <Space wrap size={6}>
                    <Tag color="success" style={{ borderRadius: 999 }}>
                      已发布
                    </Tag>
                    {item.domains.map((dm) => (
                      <Tag key={dm} color="geekblue" style={{ borderRadius: 999 }}>
                        {dm}
                      </Tag>
                    ))}
                  </Space>
                  <Title level={5} style={{ margin: '4px 0 0' }}>
                    {item.title}
                  </Title>
                  <Text type="secondary" className="mono" style={{ fontSize: 12 }}>
                    Dashboard #{item.superset_dashboard_id}
                  </Text>
                </Space>
              </Card>
            </Col>
          ))}
        </Row>
      )}
    </Space>
  );
}

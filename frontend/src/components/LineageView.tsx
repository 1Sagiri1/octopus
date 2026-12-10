import { Tag, Typography, Empty } from 'antd';
import type { LineageGraph, LineageNode } from '../api/dbt';

const { Text } = Typography;

const LAYER_COLORS: Record<string, string> = {
  ADS: 'purple',
  DWS: 'blue',
  DIM: 'cyan',
  DWD: 'geekblue',
  ODS: 'orange',
  SOURCE: 'gold',
};

interface Props {
  lineage: LineageGraph | null;
  onSelectModel: (uniqueId: string) => void;
}

export function LineageView({ lineage, onSelectModel }: Props) {
  if (!lineage || lineage.nodes.length === 0) {
    return <Empty description="暂无上下游血缘关系" image={Empty.PRESENTED_IMAGE_SIMPLE} />;
  }

  const upstream = lineage.nodes.filter((n) => n.direction === 'upstream');
  const center = lineage.nodes.filter((n) => n.direction === 'center');
  const downstream = lineage.nodes.filter((n) => n.direction === 'downstream');
  const heuristic = lineage.edges.some((e) => e.confidence === 'sql_heuristic');

  const renderCard = (node: LineageNode) => (
    <div
      key={node.unique_id}
      className={`lineage-node ${node.direction === 'center' ? 'center' : ''}`}
      onClick={() => {
        if (node.node_type === 'model') onSelectModel(node.unique_id);
      }}
      role="button"
      tabIndex={0}
      onKeyDown={(e) => {
        if (e.key === 'Enter' && node.node_type === 'model') onSelectModel(node.unique_id);
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4, flexWrap: 'wrap' }}>
        {node.warehouse_layer && (
          <Tag color={LAYER_COLORS[node.warehouse_layer] || 'default'} style={{ margin: 0, borderRadius: 999 }}>
            {node.warehouse_layer}
          </Tag>
        )}
        {node.depth > 0 && (
          <Text type="secondary" style={{ fontSize: 11 }}>
            {node.depth} 跳
          </Text>
        )}
      </div>
      <div className="mono" style={{ fontSize: 12.5, fontWeight: 600, wordBreak: 'break-all' }}>
        {node.name}
      </div>
      {node.description && (
        <div style={{ fontSize: 12, color: '#64748b', marginTop: 4 }}>{node.description}</div>
      )}
    </div>
  );

  return (
    <div>
      <div style={{ marginBottom: 10, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <Text type="secondary" style={{ fontSize: 12 }}>
          点击任意模型节点可跳转查看详情与血缘（共 {lineage.nodes.length} 个节点 / {lineage.edges.length} 条边）
        </Text>
        <Tag color={heuristic ? 'warning' : 'success'} style={{ borderRadius: 999 }}>
          {heuristic ? 'SQL 静态启发式血缘' : 'Manifest 精确血缘'}
        </Tag>
      </div>
      <div className="lineage-grid">
        <div className="lineage-lane">
          <div style={{ fontSize: 12, fontWeight: 600, color: '#475569', marginBottom: 10 }}>
            上游依赖 ({upstream.length})
          </div>
          {upstream.length ? upstream.map(renderCard) : <Text type="secondary">无上游节点</Text>}
        </div>
        <div className="lineage-lane">
          <div style={{ fontSize: 12, fontWeight: 600, color: '#4f46e5', marginBottom: 10 }}>当前模型</div>
          {center.map(renderCard)}
        </div>
        <div className="lineage-lane">
          <div style={{ fontSize: 12, fontWeight: 600, color: '#475569', marginBottom: 10 }}>
            下游引用 ({downstream.length})
          </div>
          {downstream.length ? downstream.map(renderCard) : <Text type="secondary">无下游模型</Text>}
        </div>
      </div>
    </div>
  );
}

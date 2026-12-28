import http from '@/api/http'
import { useFlowStore } from '@/stores/useFlowStore'
import useProjectDocStore from '@/stores/useProjectDocStore'

export interface AiCanvasPatchOp {
  action: 'add' | 'update' | 'delete' | 'move' | 'toggle'
  node_id?: string
  index?: number
  atomic_id?: string
  alias?: string
  args?: Record<string, any>
  output_var?: string
  enabled?: boolean
}

export interface CanvasPatchResult {
  applied_count: number
  applied_ops: Record<string, any>[]
  nodes: Record<string, any>[]
  semantics: {
    node_count: number
    nodes: Record<string, any>[]
  }
}

export async function extractCanvasSemantics(nodes: Record<string, any>[]) {
  const res = await http.post<any>('/scheduler/mcp/', {
    jsonrpc: '2.0',
    id: Date.now(),
    method: 'tools/call',
    params: {
      name: 'astron_canvas_semantics',
      arguments: { nodes },
    },
  })
  return res?.data?.result?.structuredContent ?? (res as any)?.result?.structuredContent ?? null
}

export async function applyCanvasPatch(
  nodes: Record<string, any>[],
  ops: AiCanvasPatchOp[],
): Promise<CanvasPatchResult | null> {
  const res = await http.post<any>('/scheduler/mcp/', {
    jsonrpc: '2.0',
    id: Date.now(),
    method: 'tools/call',
    params: {
      name: 'astron_canvas_patch',
      arguments: { nodes, ops },
    },
  })
  return res?.data?.result?.structuredContent ?? (res as any)?.result?.structuredContent ?? null
}

/**
 * Live designer bridge connecting the Arrange Pinia flow canvas to Local MCP
 * `astron_canvas_semantics` / `astron_canvas_patch`.
 */
export function useAiCanvasBridge() {
  const flowStore = useFlowStore()
  const docStore = useProjectDocStore()

  async function inspectLiveCanvas() {
    const nodes = (flowStore.simpleFlowUIData || []) as unknown as Record<string, any>[]
    return extractCanvasSemantics(nodes)
  }

  async function patchLiveCanvas(ops: AiCanvasPatchOp[]) {
    const currentNodes = (flowStore.simpleFlowUIData || []) as unknown as Record<string, any>[]
    const patched = await applyCanvasPatch(currentNodes, ops)
    if (!patched || !Array.isArray(patched.nodes)) {
      return null
    }
    const nextNodes = patched.nodes as unknown as RPA.Atom[]
    flowStore.setSimpleFlowUIData(nextNodes, Math.max(0, nextNodes.length - 1))
    if (typeof (docStore as any).saveFlow === 'function') {
      (docStore as any).saveFlow()
    }
    return patched
  }

  const bridge = {
    inspectLiveCanvas,
    patchLiveCanvas,
  }

  if (typeof window !== 'undefined') {
    (window as any).__astronAiCanvas = bridge
  }

  return bridge
}

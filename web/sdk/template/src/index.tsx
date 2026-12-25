import { Panel } from "@sota-yang/noeta-ui";
import { SLOTS, type PluginContext } from "@sota-yang/noeta-web-sdk";

export function activate(ctx: PluginContext): () => void {
  return ctx.slots.add(SLOTS.sidebar, { key: "hello", mount: "keyed" }, () => <Panel title="Hello">Task {ctx.client.taskId}</Panel>);
}

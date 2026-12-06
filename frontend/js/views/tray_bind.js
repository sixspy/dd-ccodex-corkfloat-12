const ViewTrayBind = {
  props: ["canWrite"],
  data() {
    return {
      blanks: [],
      trays: [],
      lots: [],
      bindings: [],
      err: "",
      msg: "",
      nt: { tray_code: "", blank_id: null, note: "" },
      nl: { lot_code: "", blank_id: null },
      bd: { lot_id: null, tray_id: null, note: "" },
    };
  },
  computed: {
    lotBy() { return Object.fromEntries((this.lots || []).map((l) => [l.id, l])); },
    trayBy() { return Object.fromEntries((this.trays || []).map((t) => [t.id, t])); },
  },
  async mounted() {
    await this.reload();
  },
  methods: {
    stateClass(b) {
      return b.state === "正式" ? "badge" : "badge warn";
    },
    async reload() {
      try {
        const [b, t, l, bd] = await Promise.all([
          CorkApi.blanks(),
          CorkApi.trays(),
          CorkApi.lots(),
          CorkApi.bindings(),
        ]);
        this.blanks = b.items || [];
        this.trays = t.items || [];
        this.lots = l.items || [];
        this.bindings = bd.items || [];
        if (!this.nt.blank_id && this.blanks.length) this.nt.blank_id = this.blanks[0].id;
        if (!this.nl.blank_id && this.blanks.length) this.nl.blank_id = this.blanks[0].id;
        this.err = "";
      } catch (e) {
        this.err = e.message;
      }
    },
    async addTray() {
      if (!this.canWrite) return;
      try {
        await CorkApi.registerTray(this.nt);
        this.msg = "冲坯托已登记";
        this.nt.tray_code = "";
        await this.reload();
      } catch (e) {
        this.err = e.message;
      }
    },
    async addLot() {
      if (!this.canWrite) return;
      try {
        await CorkApi.registerLot(this.nl);
        this.msg = "浮选批号已登记";
        this.nl.lot_code = "";
        await this.reload();
      } catch (e) {
        this.err = e.message;
      }
    },
    async doBind() {
      if (!this.canWrite) return;
      try {
        const r = await CorkApi.bindTray(this.bd);
        this.msg = r.item.state === "正式" ? "绑定已落正式" : "不同源，已记入纠绑暂存";
        await this.reload();
      } catch (e) {
        this.err = e.message;
      }
    },
    async confirm(id) {
      if (!this.canWrite) return;
      try {
        await CorkApi.confirmRebind(id);
        this.msg = "纠绑已确认改源";
        await this.reload();
      } catch (e) {
        this.err = e.message;
      }
    },
  },
  template: `
  <div>
    <div class="cols-2">
      <div class="panel">
        <h2>冲坯托登记</h2>
        <div class="form-row"><label>托号</label><input v-model="nt.tray_code" :disabled="!canWrite" placeholder="TRAY-..." /></div>
        <div class="form-row"><label>所属冲坯 id</label><input type="number" v-model.number="nt.blank_id" :disabled="!canWrite" /></div>
        <div class="form-row"><label>备注</label><input v-model="nt.note" :disabled="!canWrite" /></div>
        <button class="btn" :disabled="!canWrite" @click="addTray">登记托</button>
      </div>
      <div class="panel">
        <h2>浮选批号登记</h2>
        <div class="form-row"><label>批号</label><input v-model="nl.lot_code" :disabled="!canWrite" placeholder="FL-..." /></div>
        <div class="form-row"><label>所属冲坯 id</label><input type="number" v-model.number="nl.blank_id" :disabled="!canWrite" /></div>
        <button class="btn" :disabled="!canWrite" @click="addLot">登记批号</button>
      </div>
    </div>
    <div class="panel">
      <h2>绑托</h2>
      <p style="font-size:.85rem;color:#5a6b60;margin-bottom:.6rem">批号与托须同属一个冲坯批才落正式；不同源一律记入纠绑暂存并锁死取样源。</p>
      <div class="form-row"><label>批号</label>
        <select v-model.number="bd.lot_id" :disabled="!canWrite">
          <option :value="null">选择批号</option>
          <option v-for="l in lots" :key="l.id" :value="l.id">{{l.lot_code}} (冲坯 {{l.blank_id}})</option>
        </select>
      </div>
      <div class="form-row"><label>托</label>
        <select v-model.number="bd.tray_id" :disabled="!canWrite">
          <option :value="null">选择托</option>
          <option v-for="t in trays" :key="t.id" :value="t.id">{{t.tray_code}} (冲坯 {{t.blank_id}})</option>
        </select>
      </div>
      <button class="btn" :disabled="!canWrite" @click="doBind">落绑定</button>
    </div>
    <div class="panel">
      <h2>绑定台账</h2>
      <table class="data">
        <thead><tr><th>批号</th><th>托号</th><th>批冲坯 / 托冲坯</th><th>同源</th><th>状态</th><th></th></tr></thead>
        <tbody>
          <tr v-for="b in bindings" :key="b.id">
            <td>{{b.lot_code}}</td><td>{{b.tray_code}}</td>
            <td>{{b.lot_blank_id}} / {{b.tray_blank_id}}</td>
            <td :style="{color: b.relation_valid ? '#1f6b5c' : '#a33'}">{{ b.relation_valid ? '同源' : '错源' }}</td>
            <td><span :class="stateClass(b)">{{b.state}}</span></td>
            <td><button v-if="b.state==='纠绑暂存'" class="btn ghost" :disabled="!canWrite || !b.relation_valid" @click="confirm(b.id)">确认纠绑</button></td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-if="msg" style="color:#1f6b5c">{{msg}}</p>
    <p v-if="err" class="err">{{err}}</p>
  </div>
  `,
};

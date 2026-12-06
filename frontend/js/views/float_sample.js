const ViewFloatSample = {
  props: ["canWrite"],
  data() {
    return {
      page: [],
      samples: [],
      violations: 0,
      gate: null,
      err: "",
      msg: "",
      lm: {},
      so: { sample_code: "", lot_id: null, tray_id: null, measured_rd: 220 },
      cc: { lot_id: null, text: "" },
    };
  },
  async mounted() {
    await this.reload();
  },
  methods: {
    async reload() {
      try {
        const [p, s] = await Promise.all([CorkApi.floatPage(), CorkApi.samples()]);
        this.page = p.items || [];
        this.samples = s.items || [];
        this.violations = s.violations || 0;
        if (!this.cc.lot_id && this.page.length) this.cc.lot_id = this.page[0].lot_id;
        if (this.cc.lot_id) await this.loadGate();
        this.err = "";
      } catch (e) {
        this.err = e.message;
      }
    },
    async loadGate() {
      try {
        if (!this.cc.lot_id) return;
        const g = await CorkApi.conclusionGate(this.cc.lot_id);
        this.gate = g.data;
      } catch (e) {
        this.err = e.message;
      }
    },
    async selectLot(lot) {
      this.so.lot_id = lot.lot_id;
      this.so.tray_id = lot.formal_tray_id || lot.pending_tray_id || null;
      this.cc.lot_id = lot.lot_id;
      await this.loadGate();
    },
    async doOpen() {
      if (!this.canWrite) return;
      try {
        await CorkApi.openSample(this.so);
        this.msg = "取样已开";
        this.so.sample_code = "";
        await this.reload();
      } catch (e) {
        this.err = e.message;
      }
    },
    async doFormal(id) {
      if (!this.canWrite) return;
      try {
        await CorkApi.sampleFormal(id);
        this.msg = "取样已升正式";
        await this.reload();
      } catch (e) {
        this.err = e.message;
      }
    },
    async doPublish() {
      if (!this.canWrite) return;
      try {
        await CorkApi.issueConclusion(this.cc);
        this.msg = "结论已发布";
        await this.reload();
      } catch (e) {
        this.err = e.message;
      }
    },
  },
  template: `
  <div>
    <div class="panel">
      <h2>浮选页 · 批号绑托同源核查</h2>
      <p v-if="violations" class="err">正式表存在 {{violations}} 条错源取样，结论不可发。</p>
      <table class="data">
        <thead><tr><th>批号</th><th>批冲坯</th><th>正式托</th><th>同源</th><th>暂存托</th><th>暂存同源</th><th></th></tr></thead>
        <tbody>
          <tr v-for="p in page" :key="p.lot_id">
            <td>{{p.lot_code}}</td>
            <td>{{p.lot_blank_id}}</td>
            <td>{{p.formal_tray_code || '—'}} ({{p.formal_tray_blank_id ?? '—'}})</td>
            <td :style="{color: p.same_source === true ? '#1f6b5c' : (p.same_source === false ? '#a33' : '#888')}">
              {{ p.same_source === true ? '同源' : (p.same_source === false ? '错源' : '未绑') }}
            </td>
            <td>{{p.pending_tray_code || '—'}}</td>
            <td :style="{color: p.pending_same_source === false ? '#a33' : '#888'}">
              {{ p.pending_same_source === true ? '同源' : (p.pending_same_source === false ? '错源' : '—') }}
            </td>
            <td><button class="btn ghost" @click="selectLot(p)">选此批</button></td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="cols-2">
      <div class="panel">
        <h2>取样开立</h2>
        <p style="font-size:.85rem;color:#5a6b60;margin-bottom:.6rem">关系不合法或存在待确认纠绑时，取样主行根本不创建。</p>
        <div class="form-row"><label>取样单号</label><input v-model="so.sample_code" :disabled="!canWrite" placeholder="SP-..." /></div>
        <div class="form-row"><label>批号 id</label><input type="number" v-model.number="so.lot_id" :disabled="!canWrite" /></div>
        <div class="form-row"><label>托 id</label><input type="number" v-model.number="so.tray_id" :disabled="!canWrite" /></div>
        <div class="form-row"><label>实测密度</label><input type="number" v-model.number="so.measured_rd" :disabled="!canWrite" /></div>
        <button class="btn" :disabled="!canWrite" @click="doOpen">开取样</button>
      </div>
      <div class="panel">
        <h2>结论发布</h2>
        <div class="form-row"><label>批号 id</label><input type="number" v-model.number="cc.lot_id" :disabled="!canWrite" @change="loadGate" /></div>
        <div v-if="gate" style="font-size:.85rem;margin:.4rem 0">
          <span :class="gate.publishable ? 'badge' : 'badge warn'">
            {{ gate.publishable ? '可发布' : '不可发布' }}
          </span>
          <ul v-if="!gate.publishable" style="margin:.35rem 0 0 1.1rem;color:#a33">
            <li v-for="r in gate.reasons" :key="r">{{r}}</li>
          </ul>
        </div>
        <div class="form-row"><label>结论</label><input v-model="cc.text" :disabled="!canWrite" /></div>
        <button class="btn" :disabled="!canWrite || (gate && !gate.publishable)" @click="doPublish">发布结论</button>
      </div>
    </div>
    <div class="panel">
      <h2>取样台账</h2>
      <table class="data">
        <thead><tr><th>单号</th><th>批号</th><th>托</th><th>批/托冲坯</th><th>源锁</th><th>状态</th><th>可取</th><th></th></tr></thead>
        <tbody>
          <tr v-for="s in samples" :key="s.id">
            <td>{{s.sample_code}}</td><td>{{s.lot_code}}</td><td>{{s.tray_code}}</td>
            <td :style="{color: s.lot_blank_id === s.tray_blank_id ? '#1f6b5c' : '#a33'}">{{s.lot_blank_id}} / {{s.tray_blank_id}}</td>
            <td>{{s.source_locked ? '锁' : '—'}}</td>
            <td><span class="badge">{{s.mode}}</span></td>
            <td>{{s.pickable ? '是' : '否'}}</td>
            <td><button v-if="s.mode!=='正式'" class="btn ghost" :disabled="!canWrite" @click="doFormal(s.id)">升正式</button></td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-if="msg" style="color:#1f6b5c">{{msg}}</p>
    <p v-if="err" class="err">{{err}}</p>
  </div>
  `,
};

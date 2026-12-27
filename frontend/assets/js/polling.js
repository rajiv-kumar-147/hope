export class PollingManager {
  constructor({ documentRef = document } = {}) {
    this.document = documentRef;
    this.tasks = new Map();
    this.hidden = Boolean(documentRef.hidden);
    this.onVisibility = () => {
      this.hidden = Boolean(this.document.hidden);
      if (this.hidden) this.tasks.forEach((task) => clearTimeout(task.timer));
      else this.tasks.forEach((task) => this.schedule(task, 0));
    };
    documentRef.addEventListener?.("visibilitychange", this.onVisibility);
  }
  watch(key, fetcher, onData, { interval = 5000, terminal = (value) => value?.terminal } = {}) {
    this.stop(key);
    const task = { key, fetcher, onData, interval, terminal, failures: 0, timer: null, stopped: false, running: false };
    this.tasks.set(key, task);
    this.schedule(task, 0);
    return () => this.stop(key);
  }
  schedule(task, delay) {
    clearTimeout(task.timer);
    if (task.stopped || this.hidden) return;
    task.timer = setTimeout(() => this.run(task), delay);
  }
  async run(task) {
    if (task.running || task.stopped || this.hidden) return;
    task.running = true;
    try {
      const value = await task.fetcher();
      task.failures = 0;
      task.onData(value, null);
      if (task.terminal(value)) return this.stop(task.key);
      this.schedule(task, task.interval);
    } catch (error) {
      task.failures += 1;
      task.onData(null, error);
      this.schedule(task, Math.min(task.interval * (2 ** task.failures), 60000));
    } finally { task.running = false; }
  }
  stop(key) {
    const task = this.tasks.get(key);
    if (!task) return;
    task.stopped = true;
    clearTimeout(task.timer);
    this.tasks.delete(key);
  }
  stopAll() { [...this.tasks.keys()].forEach((key) => this.stop(key)); }
  destroy() { this.stopAll(); this.document.removeEventListener?.("visibilitychange", this.onVisibility); }
}

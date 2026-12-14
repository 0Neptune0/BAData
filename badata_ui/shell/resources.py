from badata.i18n.i18n import tr


class ResourceActions:
    """shell / resources behavior for MainWindow."""

    def _extract_unity_resources(self, resource_path):
        """Run Unity extraction off the UI thread and load the resulting JSON."""
        if getattr(self, "_resource_extraction_worker", None) is not None:
            if self._resource_extraction_worker.isRunning():
                self.settings_page.show_resource_status(tr("正在解包资源，请稍候。"))
                return
        try:
            from badata.resources.resource_extractor import ExtractUnityResourcesWorker
        except ImportError as error:
            self._on_unity_resource_error(
                f"{tr('资源解包依赖不可用: ')}{error}. {tr('请安装 UnityPy==1.25.4、TypeTreeGeneratorAPI==0.0.10 与 cryptography==50.0.2。')}"
            )
            return

        self.settings.set("unity_resource_path", resource_path)
        worker = ExtractUnityResourcesWorker(resource_path, self._resource_output_dir, self)
        self._resource_extraction_worker = worker
        worker.progress.connect(self._on_unity_resource_progress)
        worker.succeeded.connect(self._on_unity_resources_extracted)
        worker.failed.connect(self._on_unity_resource_error)
        worker.finished.connect(lambda worker=worker: self._cleanup_resource_worker(worker))
        worker.start()

    def _cleanup_resource_worker(self, worker):
        if getattr(self, "_resource_extraction_worker", None) is worker:
            self._resource_extraction_worker = None
        worker.deleteLater()

    def _on_unity_resource_progress(self, text):
        page = getattr(self, "settings_page", None)
        if page is not None:
            page.show_resource_progress(text)

    def _on_unity_resource_error(self, text):
        page = getattr(self, "settings_page", None)
        if page is not None:
            page.show_resource_error(text)

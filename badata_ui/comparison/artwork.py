from badata_ui.record_artwork import RecordArtwork


_COMPARE_THUMBNAIL_SIZE = (34, 18)


def _add_compare_artwork(layout, kind, record):
    artwork = RecordArtwork(max_size=_COMPARE_THUMBNAIL_SIZE)
    layout.addWidget(artwork)
    artwork.set_record(kind, record)

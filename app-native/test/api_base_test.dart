import 'package:bwg_app_native/api.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('the web build only calls the origin that served it', () {
    for (final host in ['mrsm.bwgvl.org', 'bwg.mrsm.io']) {
      expect(
        Api.basesFor(Uri.parse('https://$host/bwg-app/?ride=ABCD'), web: true),
        ['https://$host'],
      );
    }
  });

  test('native builds and local web development keep the prod-first list', () {
    expect(Api.basesFor(Uri.parse('file:///'), web: false), Api.bases);
    expect(Api.basesFor(Uri.parse('http://localhost:5000/'), web: true), Api.bases);
  });
}

"""Read-only check of the two synthetic recipient alert cases."""
import json
import os

from sqlalchemy import create_engine, text

cases = {
    'bank-a': 'd89811c2-e871-4713-838c-e7d26a4b2381',
    'bank-b': '55fe1cfe-36aa-4716-8b11-9d0c8ec4aab7',
}
result = {}
for bank, url in json.loads(os.environ['BANK_DATABASE_URLS']).items():
    engine = create_engine(url)
    with engine.connect() as conn:
        conn.exec_driver_sql('SET TRANSACTION READ ONLY')
        data = conn.execute(text('''
            SELECT ac.full_name AS alert_subject, sc.full_name AS sender,
                dc.full_name AS recipient, t.amount, t.currency,
                s.customer_id AS sender_id, d.customer_id AS recipient_id,
                t.occurred_at
            FROM cases cs JOIN alerts a USING(alert_id)
            JOIN customers ac ON a.customer_id=ac.customer_id
            JOIN transactions t USING(transaction_id)
            JOIN accounts s ON s.account_id=t.source_account_id
            JOIN customers sc ON sc.customer_id=s.customer_id
            JOIN accounts d ON d.account_id=t.destination_account_id
            JOIN customers dc ON dc.customer_id=d.customer_id
            WHERE cs.case_id=:id
        '''), {'id': cases[bank]}).mappings().one()
        config = conn.execute(text('''
            SELECT ic.parameters FROM investigation_runs ir
            JOIN investigation_configurations ic USING(configuration_id)
            WHERE ir.case_id=:id AND ir.status='COMPLETE'
        '''), {'id': cases[bank]}).scalar_one()
        checks = {}
        for role in ['sender', 'recipient']:
            history = conn.execute(text('''
                SELECT count(*) AS n, avg(t.amount) AS mean
                FROM transactions t JOIN accounts a ON t.source_account_id=a.account_id
                WHERE a.customer_id=:id AND occurred_at>=:end-(:days*interval '1 day')
                    AND occurred_at<:end
            '''), {'id': data[role+'_id'], 'end': data['occurred_at'],
                   'days': config['history_days']}).mappings().one()
            velocity = conn.execute(text('''
                SELECT count(*) FROM transactions t
                JOIN accounts a ON t.source_account_id=a.account_id
                WHERE a.customer_id=:id AND occurred_at>=:end-(:hours*interval '1 hour')
                    AND occurred_at<=:end
            '''), {'id': data[role+'_id'], 'end': data['occurred_at'],
                   'hours': config['velocity_hours']}).scalar_one()
            checks[role] = {'history_count': history['n'], 'mean': history['mean'],
                            'amount_multiple': data['amount']/history['mean'] if history['mean'] else None,
                            'velocity_count': velocity}
        result[bank] = {'case': cases[bank], 'subject': data['alert_subject'],
                        'sender': data['sender'], 'recipient': data['recipient'],
                        'amount': data['amount'], 'currency': data['currency'],
                        'history_days': config['history_days'],
                        'velocity_hours': config['velocity_hours'], 'computations': checks}
    engine.dispose()
print(json.dumps(result, default=str, indent=2))

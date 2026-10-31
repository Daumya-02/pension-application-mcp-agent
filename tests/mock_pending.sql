SELECT setval(pg_get_serial_sequence('applications', 'id'), (SELECT MAX(id) FROM applications));

DELETE FROM audit_log WHERE application_id IN (SELECT id FROM applications WHERE application_no IN ('SSP26900001','SSP26900002','SSP26900003','SSP26900004'));
DELETE FROM applications WHERE application_no IN ('SSP26900001','SSP26900002','SSP26900003','SSP26900004');
INSERT INTO applications (application_no, applicant_name, mobile, dob, gender, marital_status, village, block, bank_account, ifsc, doc_path, status, submitted_at) VALUES
('SSP26900001', 'Test Pending One',   '9000000001', '1950-01-01', 'Female', 'Widowed', 'Test Village', 'Namti',    '123456789012', 'SBIN0003077', '', 'PENDING',  now() - interval '1 day'),
('SSP26900002', 'Test Pending Two',   '9000000002', '1952-05-15', 'Male',   'Married', 'Test Village', 'Khelua',   '123456789013', 'SBIN0003077', '', 'PENDING',  now() - interval '2 days'),
('SSP26900003', 'Test Pending Three', '9000000003', '1948-09-30', 'Female', 'Widowed', 'Test Village', 'Rajapara', '123456789014', 'SBIN0003077', '', 'PENDING',  now() - interval '3 days'),
('SSP26900004', 'Test Approved Four', '9000000004', '1949-07-07', 'Female', 'Widowed', 'Test Village', 'Namti',    '123456789015', 'SBIN0003077', '', 'APPROVED', now() - interval '4 days');